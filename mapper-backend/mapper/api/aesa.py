# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""AESA API: Multi-D allocation model endpoints.

Reference data (boundary sets, Multi-D defaults, SSP trajectories, carbon
budget options, default sharing values), per-project AESA configurations,
compute endpoint, and xlsx export.
"""
from __future__ import annotations

import io
import re
import uuid
from datetime import datetime, timezone

from pydantic import ValidationError
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile, File

from mapper.api.project_guard import verify_calculation_project, verify_project_state
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from mapper.api.impact import _TASKS as IMPACT_TASKS, _TASK_LOCK as IMPACT_LOCK
from mapper.api.dsm import _current_project, _get_system
from mapper.core import aesa_session_storage, aesa_storage, sharing_preset_storage
from mapper.core import project_gate
from mapper.core import method_provenance as _mprov_mod
from mapper.core.aesa_engine import (
    AESAEngine,
    BUILTIN_PRINCIPLES,
    MULTI_D_DEFAULTS,
    build_carbon_budget,
    carbon_budget_vintage,
    build_default_multi_d_config,
    build_default_sharing_preset,
    co2e_conversion_for_budget,
    load_boundary_sets,
    single_product_to_impact_result,
    prospective_single_product_to_impact_result,
    load_carbon_budget_options,
    load_sharing_data,
    load_ssp_trajectories,
    resolve_sharing,
    suggest_method_mapping,
    aesa_coverage_gaps,
    aesa_known_limits,
    resolve_method_mapping,
)
from mapper.models.aesa_schemas import (
    AESAComputeRequest,
    AESAComputeResult,
    AESAConfigBundle,
    AESAConfiguration,
    AESAConfigurationCreate,
    AESAAxisEntry,
    AESACase,
    AESACell,
    AESAExportRequest,
    AESAExportSaveResponse,
    AESASession,
    AESASessionCreate,
    AESASessionRename,
    BoundarySet,
    CarbonBudgetConfig,
    CategoryAssignment,
    DownscalingChain,
    DownscalingLayer,
    MethodPBMapping,
    PlanetaryBoundary,
    PrincipleDefinition,
    RESOLUTION_MODES,
    SharingPreset,
    SharingPresetCreate,
)
from mapper.models.bom_schemas import ImpactAssessmentResult


from mapper.core import export_names as en
from mapper.api.cohort_export import excel_response, strip_cohort_prefix


router = APIRouter(prefix="/aesa", tags=["aesa"])


# ─── Reference data ──────────────────────────────────────────────────────────


@router.get("/boundary-sets")
async def get_boundary_sets() -> list[BoundarySet]:
    return list(load_boundary_sets().values())


@router.get("/boundary-sets/{set_id}")
async def get_boundary_set(set_id: str) -> BoundarySet:
    sets = load_boundary_sets()
    if set_id not in sets:
        raise HTTPException(status_code=404, detail=f"Boundary set '{set_id}' not found")
    return sets[set_id]


@router.get("/multi-d-defaults")
async def get_multi_d_defaults() -> list[dict]:
    """Returns the default per-PB sharing-principle assignments."""
    return [
        {"pb_id": pb_id, "principle": principle, "justification": just}
        for pb_id, (principle, just) in MULTI_D_DEFAULTS.items()
    ]


@router.get("/sharing-data")
async def get_sharing_data() -> dict:
    return load_sharing_data()


@router.get("/ssp-trajectories")
async def get_ssp_trajectories() -> list[dict]:
    return load_ssp_trajectories()


@router.get("/carbon-budget-options")
async def get_carbon_budget_options() -> list[dict]:
    return load_carbon_budget_options()


@router.post("/method-mapping/suggest")
async def post_method_mapping_suggest(body: dict) -> list[MethodPBMapping]:
    """Body: ``{"methods": [[...], ...], "boundary_set_id": "Sala2020_EF"}``."""
    methods = body.get("methods") or []
    set_id = body.get("boundary_set_id", "Sala2020_EF")
    sets = load_boundary_sets()
    bset = sets.get(set_id)
    if bset is None:
        raise HTTPException(status_code=404, detail=f"Boundary set '{set_id}' not found")
    return suggest_method_mapping(methods, bset)


@router.get("/defaults")
async def get_defaults() -> dict:
    """Full bundle a fresh UI can load in one call: boundary set(s), Multi-D
    defaults, sharing data, SSP list, carbon budget options, plus a
    ready-built default MultiDConfig + CarbonBudgetConfig."""
    return {
        "boundary_sets": [bs.model_dump() for bs in load_boundary_sets().values()],
        "multi_d_defaults": [
            {"pb_id": pb_id, "principle": principle, "justification": just}
            for pb_id, (principle, just) in MULTI_D_DEFAULTS.items()
        ],
        "sharing_data": load_sharing_data(),
        "ssp_trajectories": load_ssp_trajectories(),
        # Attach each option's per-budget CO2→CO2e conversion so the frontend can
        # patch `co2e_conversion` when the user switches the budget option
        # (the factor is temperature/x-dependent, recomputed per option).
        "carbon_budget_options": [
            {**o, "co2e_conversion": co2e_conversion_for_budget(o).model_dump()}
            for o in load_carbon_budget_options()
        ],
        "default_multi_d": build_default_multi_d_config().model_dump(),
        "default_carbon_budget": build_carbon_budget().model_dump(),
    }


# ─── Configuration CRUD ──────────────────────────────────────────────────────


@router.get("/configurations", response_model=list[AESAConfiguration])
async def get_configurations() -> list[AESAConfiguration]:
    project = _current_project()
    raw = aesa_storage.load_all(project)
    out: list[AESAConfiguration] = []
    for r in raw:
        try:
            out.append(AESAConfiguration(**r))
        except Exception:
            continue
    out.sort(key=lambda c: c.created_at, reverse=True)
    return out


@router.get("/configurations/{config_id}", response_model=AESAConfiguration)
async def get_configuration(config_id: str) -> AESAConfiguration:
    project = _current_project()
    raw = aesa_storage.load(project, config_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="AESA configuration not found")
    return AESAConfiguration(**raw)


def _check_system(mfa_system_id: str | None) -> None:
    """404 on a NAMED system that does not exist. A single-product
    configuration names none, and used to 404 here because the route looked
    up whatever it was given, ``None`` included."""
    if mfa_system_id:
        _get_system(mfa_system_id)


def _config_from_body(
    body: AESAConfigurationCreate, config_id: str, created_at: str,
) -> AESAConfiguration:
    """Every client-settable field, in one place for create AND update.

    Both routes used to list fields by hand and both left out ``sharing``,
    ``sharing_preset_id`` and ``dsm_scenario_id``: a customised sharing chain,
    the preset bookmark and the cascade's scenario pick were silently dropped
    on every save. Copying the body's fields wholesale is what stops the next
    added field going the same way."""
    return AESAConfiguration(
        id=config_id, created_at=created_at,
        # Written by the current model, so the storage layer's one-time
        # "drop derived copies" migration must never run on it. Without the
        # flag, a customised sharing chain saved here would be cleared on its
        # first load -- saving would look fixed and still lose it.
        derived_defaults_migrated=True,
        **body.model_dump(exclude_unset=False),
    )


@router.post(
    "/configurations",
    response_model=AESAConfiguration,
    dependencies=[Depends(verify_project_state)],
)
async def post_configuration(body: AESAConfigurationCreate) -> AESAConfiguration:
    _check_system(body.mfa_system_id)
    project = _current_project()
    config = _config_from_body(
        body, uuid.uuid4().hex, datetime.now(timezone.utc).isoformat(),
    )
    aesa_storage.save(project, config.model_dump())
    return config


@router.put("/configurations/{config_id}", response_model=AESAConfiguration)
async def put_configuration(
    config_id: str, body: AESAConfigurationCreate,
) -> AESAConfiguration:
    project = _current_project()
    existing = aesa_storage.load(project, config_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="AESA configuration not found")
    _check_system(body.mfa_system_id)
    updated = _config_from_body(
        body, config_id, existing.get("created_at") or datetime.now(timezone.utc).isoformat(),
    )
    aesa_storage.save(project, updated.model_dump())
    return updated


@router.delete("/configurations/{config_id}")
async def delete_configuration(config_id: str) -> dict:
    project = _current_project()
    deleted = aesa_storage.delete(project, config_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="AESA configuration not found")
    return {"deleted": True}


# ─── Saved sessions (Patch 4R) ───────────────────────────────────────────────


@router.get("/sessions", response_model=list[AESASession])
async def list_sessions() -> list[AESASession]:
    project = _current_project()
    raw = aesa_session_storage.load_all(project)
    out: list[AESASession] = []
    for r in raw:
        try:
            out.append(AESASession(**r))
        except Exception:
            # Skip malformed sessions rather than 500ing the list. A
            # corrupt file (manual edit, schema drift) shouldn't block
            # access to the remaining sessions.
            continue
    return out


@router.get("/sessions/{session_id}", response_model=AESASession)
async def get_session(session_id: str) -> AESASession:
    project = _current_project()
    raw = aesa_session_storage.load(project, session_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="AESA session not found")
    return AESASession(**raw)


@router.post(
    "/sessions",
    response_model=AESASession,
    dependencies=[Depends(verify_project_state)],
)
async def create_session(body: AESASessionCreate) -> AESASession:
    project = _current_project()
    now = datetime.now(timezone.utc).isoformat()
    session = AESASession(
        id=uuid.uuid4().hex,
        name=body.name,
        project=project or "default",
        created_at=now,
        modified_at=now,
        configuration_snapshot=body.configuration_snapshot,
        result=body.result,
        upstream_ia_task_id=body.upstream_ia_task_id,
        # Patch 4T — round-trip the display filter. ``None`` (default)
        # restores as "show all" on load; an explicit list narrows the
        # view to the saved subset.
        displayed_indicators=body.displayed_indicators,
    )
    aesa_session_storage.save(project, session.model_dump())
    return session


@router.patch("/sessions/{session_id}", response_model=AESASession)
async def rename_session(session_id: str, body: AESASessionRename) -> AESASession:
    project = _current_project()
    existing = aesa_session_storage.load(project, session_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="AESA session not found")
    existing["name"] = body.name
    existing["modified_at"] = datetime.now(timezone.utc).isoformat()
    aesa_session_storage.save(project, existing)
    return AESASession(**existing)


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str) -> dict:
    project = _current_project()
    deleted = aesa_session_storage.delete(project, session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="AESA session not found")
    return {"deleted": True}


# ─── Compute ─────────────────────────────────────────────────────────────────


def _resolve_impact(
    task_id: str | None, inline: ImpactAssessmentResult | None,
) -> ImpactAssessmentResult:
    if inline is not None:
        return inline
    if task_id is None:
        raise HTTPException(status_code=400, detail="impact_task_id or impact_result required")
    with IMPACT_LOCK:
        task = IMPACT_TASKS.get(task_id)
    if task is None or task.result is None:
        raise HTTPException(status_code=404, detail=f"Impact task {task_id} not found or not finished")
    return task.result


def _resolve_config(body: AESAComputeRequest) -> AESAConfiguration:
    if body.config is not None:
        return body.config
    if body.config_id is None:
        raise HTTPException(status_code=400, detail="config_id or config required")
    project = _current_project()
    raw = aesa_storage.load(project, body.config_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="AESA configuration not found")
    return AESAConfiguration(**raw)


@router.post("/compute", response_model=AESAComputeResult, dependencies=[Depends(verify_calculation_project)])
@project_gate.calculates("AESA")
async def post_compute(body: AESAComputeRequest) -> AESAComputeResult:
    from mapper.core.compute_metrics import measure_compute
    meter = measure_compute()
    config = _resolve_config(body)
    if body.prospective_single_product:
        # Prospective single-LCA source: the trajectory is already year-resolved
        # (background evolved with the SSP) → feed the per-year series directly,
        # NO flat adapter. SR year axis = the trajectory's years. Highest
        # precedence among the single-product / task / inline inputs.
        impact = prospective_single_product_to_impact_result(
            [(p.year, p.result) for p in body.prospective_single_product],
            system_id=config.mfa_system_id,
        )
    elif body.single_product_result is not None:
        # Static single-LCA (non-fleet) source: adapt the scalar result into the
        # per-year impact the engine consumes (reference_year sets the climate
        # annual-allowance year). Takes precedence over task/inline.
        impact = single_product_to_impact_result(
            body.single_product_result,
            reference_year=body.reference_year,
            system_id=config.mfa_system_id,
        )
    else:
        impact = _resolve_impact(body.impact_task_id, body.impact_result)
    impact, lifetime_years = _apply_impact_basis(config, body, impact)
    # The system-match check fires only when BOTH the impact and the config
    # carry a system id (fleet path, unchanged). A single-LCA source has no DSM
    # system (meta.mfa_system_id is None) → the check is skipped.
    if (impact.meta.mfa_system_id and config.mfa_system_id
            and impact.meta.mfa_system_id != config.mfa_system_id):
        raise HTTPException(
            status_code=400,
            detail="Impact result is for a different DSM system than the AESA config.",
        )
    sets = load_boundary_sets()
    bset = sets.get(config.boundary_set_id)
    if bset is None:
        raise HTTPException(
            status_code=400,
            detail=f"Boundary set '{config.boundary_set_id}' not found",
        )
    # Patch 2c — scaffold guard: a structure-only boundary set (e.g.
    # Ryberg2018_PBLCIA) is marked not-computable and/or carries null SOS
    # (pb_value). Reject with a clear message rather than crashing on a null
    # pb_value × factor or a null ef_indicator in suggest_method_mapping.
    if (not bset.computable
            or any(pb.pb_value is None for pb in bset.boundaries.values())):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Boundary set '{bset.name}' is scaffolded but not yet "
                "computable: it needs a PB-LCIA characterisation method and "
                "SOS (planetary boundary) values before AESA can compute "
                "sustainability ratios against it."
            ),
        )
    # Patch 2d — inert guard: a CO2e/GHG carbon-budget basis is opt-in and stays
    # INERT until a sourced CO2→CO2e conversion is supplied. Reject rather than
    # silently computing on the CO2 budget (wrong scope) or a fabricated factor.
    cb = config.carbon_budget
    if cb is not None and cb.budget_basis == "CO2e_GHG" and cb.co2e_ratio() is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Carbon budget set to CO2e/GHG basis but no sourced CO2→CO2e "
                "conversion supplied; supply a per-scenario conversion (ratio) "
                "or use the CO2 basis."
            ),
        )
    run_sharing = body.run_sensitivity and body.sharing_cases != []
    if run_sharing:
        result = AESAEngine.compute_with_sensitivity(
            impact.results, config, bset, principles=body.sharing_cases,
        )
    else:
        result = AESAEngine.compute(impact.results, config, bset)
    mapping = resolve_method_mapping(config, impact.results, bset)
    result.coverage_gaps = aesa_coverage_gaps(impact.coverage_gaps, mapping)
    result.known_limits = aesa_known_limits(impact.known_limits, mapping)
    result.impact_basis = config.impact_basis
    result.lifetime_years = lifetime_years

    # ── Sensitivity cases: a case x sharing matrix ───────────────────────
    #
    # Two axes. A parameter CASE changes the inventory and costs one LCA rerun
    # (``_parameter_cases``). A SHARING choice changes only the SOS, so it is
    # an engine recompute on an impact already in hand: every case, Base
    # included, is evaluated under every chosen sharing without another LCA.
    preset = resolve_sharing(config)
    names = {p.id: p.name for p in preset.principles}
    sharing_ids = list(result.sensitivity) if (run_sharing and result.sensitivity) else []

    case_axis = [AESAAxisEntry(id="base", label="Base",
                               definition=["the parameter values as they stand"])]
    sharing_axis = [AESAAxisEntry(id="base", label=f"Base chain ({preset.name})",
                                  definition=["the configured sharing chain"])]
    for pid in sharing_ids:
        sharing_axis.append(AESAAxisEntry(
            id=pid, label=f"{names.get(pid, pid)} ({pid})", definition=[_sharing_definition(pid, names)],
        ))
    matrix: list[AESACell] = [
        AESACell(case="base", sharing=pid, results=result.sensitivity[pid]) for pid in sharing_ids
    ]

    cases: list[AESACase] = []
    for pid in sharing_ids:
        cases.append(AESACase(
            id=f"sharing:{pid}", kind="sharing", label=f"Sharing: {names.get(pid, pid)}",
            definition=[_sharing_definition(pid, names)], results=result.sensitivity[pid],
        ))
    if body.parameter_cases:
        for case, definition, case_impact in await _parameter_cases(body, config, bset):
            if sharing_ids:
                res = AESAEngine.compute_with_sensitivity(
                    case_impact.results, config, bset, principles=sharing_ids,
                )
            else:
                res = AESAEngine.compute(case_impact.results, config, bset)
            case_axis.append(AESAAxisEntry(id=case, label=case, definition=definition))
            matrix.append(AESACell(case=case, sharing="base", results=res.results))
            for pid in sharing_ids:
                matrix.append(AESACell(case=case, sharing=pid, results=(res.sensitivity or {}).get(pid, [])))
            cases.append(AESACase(
                id=f"parameter:{case}", kind="parameter", label=f"Case: {case}",
                definition=definition, results=res.results,
            ))
    result.cases = cases
    if matrix:
        result.case_axis, result.sharing_axis, result.matrix = case_axis, sharing_axis, matrix
    result.impact_source = _impact_source(body, impact)
    result.compute_metrics = meter.build()
    return result


_IMPACT_SOURCE_LABELS = {
    "single_product_static": "Single product (LCA), Static",
    "single_product_prospective": "Single product (LCA), Prospective",
    "fleet_static": "System-level (DSM), Static Background",
    "fleet_projected": "System-level (DSM), Prospective Background",
}


def _impact_source(body, impact) -> str:
    """Which source fed this run, from the same precedence ``post_compute``
    applies. A fleet run reads the impact's own mode, not the config's radio."""
    if body.prospective_single_product:
        return "single_product_prospective"
    if body.single_product_result is not None:
        return "single_product_static"
    return "fleet_projected" if impact.meta.mode == "projected" else "fleet_static"


def impact_source_label(config, result) -> str:
    """The Summary's "Impact source" text. An older result without a stamp
    falls back to the config's radio only for a fleet config; a config with no
    DSM system cannot say, so it says that."""
    if result.impact_source:
        return _IMPACT_SOURCE_LABELS[result.impact_source]
    if config.mfa_system_id:
        return f"System-level (DSM), {config.impact_mode} (from the configuration; not recorded on the result)"
    return "not recorded"



async def _parameter_cases(
    body: AESAComputeRequest, config: AESAConfiguration, bset,
) -> list[tuple[str, list[str], ImpactAssessmentResult]]:
    """The impact of each parameter sensitivity case, each on its own LCA.

    Returns ``(case, definition, impact)``; the caller evaluates each impact
    under every chosen sharing (no further LCA).

    A parameter case changes the inventory, so the SR needs the impact
    recomputed under that case: the single-product LCA is re-run with
    ``parameter_scenario=case`` for the static result, or for every year of the
    prospective trajectory, through the same handler Impact Assessment uses.
    The impact basis (and its refusals) applies to each case exactly as to the
    base. A fleet source would need a full DSM x LCA run per case and is
    refused rather than approximated.
    """
    from mapper.api.lca import calculate_archetype_lca
    from mapper.api.parameters import _table_for, validate_parameter_scenarios
    from mapper.models.schemas import ArchetypeLCACalculateRequest

    if body.single_product_result is None and not body.prospective_single_product:
        raise HTTPException(status_code=400, detail=(
            "Parameter sensitivity cases in AESA need a single-product source. A fleet "
            "case needs a full DSM x LCA run per case; run those in Impact Assessment."
        ))
    validate_parameter_scenarios(body.parameter_cases)
    table = _table_for(_current_project())

    async def rerun(sp, case: str):
        return await calculate_archetype_lca(ArchetypeLCACalculateRequest(
            archetype_id=sp.archetype_id, scope=sp.scope, amount=sp.amount,
            stage_amounts=sp.stage_amounts or None,
            methods=[list(r.method) for r in sp.results],
            compute_database=sp.compute_database, parameter_scenario=case,
        ))

    out: list[tuple[str, list[str], ImpactAssessmentResult]] = []
    for case in body.parameter_cases:
        if body.prospective_single_product:
            points = [(p.year, await rerun(p.result, case)) for p in body.prospective_single_product]
            impact = prospective_single_product_to_impact_result(points, system_id=config.mfa_system_id)
        else:
            impact = single_product_to_impact_result(
                await rerun(body.single_product_result, case),
                reference_year=body.reference_year, system_id=config.mfa_system_id,
            )
        impact, _ = _apply_impact_basis(config, body, impact)
        definition = []
        for name in table.parameters:
            base_v, case_v = table.resolve(name, None), table.resolve(name, case)
            if abs(case_v - base_v) > 1e-12 * max(1.0, abs(base_v)):
                definition.append(f"{name} = {case_v:g} (base {base_v:g})")
        out.append((case, definition or ["no parameter differs from the base"], impact))
    return out


def _sensitivity_cells(result: AESAComputeResult) -> list[dict]:
    """Every (case, sharing) cell, (Base, base chain) first, for the export.

    From the matrix when the result has one; otherwise from the pre-matrix
    shapes -- ``cases`` (sharing cases are (Base, P), parameter cases are
    (case, base chain)) or, older still, ``sensitivity`` alone."""
    if result.matrix:
        c_lab = {a.id: a.label for a in result.case_axis}
        s_lab = {a.id: ("Base chain" if a.id == "base" else a.id) for a in result.sharing_axis}
        cells = [{"case": "base", "sharing": "base", "case_label": "Base", "sharing_label": "Base chain",
                  "results": result.results}]
        for m in result.matrix:
            cells.append({"case": m.case, "sharing": m.sharing,
                          "case_label": c_lab.get(m.case, m.case), "sharing_label": s_lab.get(m.sharing, m.sharing),
                          "results": m.results})
        return cells
    cells = [{"case": "base", "sharing": "base", "case_label": "Base", "sharing_label": "Base chain",
              "results": result.results}]
    legacy = list(result.cases) or [
        AESACase(id=f"sharing:{p}", kind="sharing", label=f"Sharing: {p}", results=rows)
        for p, rows in (result.sensitivity or {}).items()
    ]
    for c in legacy:
        key = c.id.split(":", 1)[1] if ":" in c.id else c.id
        if c.kind == "sharing":
            cells.append({"case": "base", "sharing": key, "case_label": "Base", "sharing_label": key,
                          "results": c.results})
        else:
            cells.append({"case": key, "sharing": "base", "case_label": key, "sharing_label": "Base chain",
                          "results": c.results})
    return cells


def _sharing_definition(pid: str, names: dict[str, str]) -> str:
    return (f"Every category-specific layer uses {pid} ({names.get(pid, pid)}); "
            f"fixed layers use it where they hold {pid} data, else their own principle.")


def _apply_impact_basis(
    config: AESAConfiguration, body: AESAComputeRequest, impact: ImpactAssessmentResult,
) -> tuple[ImpactAssessmentResult, float | None]:
    """``as_computed`` passes the impact through; ``per_year`` divides it by the
    run's lifetime, after refusing every case where that would be wrong.

    The refusals are the point. Dividing a per-year impact by the lifetime
    under-reports it by that factor and still produces a plausible SR, so each
    case where the division would be meaningless says so instead of computing.
    """
    if config.impact_basis != "per_year":
        return impact, None
    sp = body.single_product_result
    if sp is None and body.prospective_single_product:
        sp = body.prospective_single_product[0].result
    if sp is None:
        raise HTTPException(status_code=400, detail=(
            "Functional unit 'per year' applies to single-product runs. A fleet's "
            "yearly impact is already per year; use 'as computed'."
        ))
    meta = body.single_product_stage_meta
    years = meta.entered_years() if meta is not None else None
    if years is None:
        used = ("1 year" if meta.preset == "1year" else "custom amounts without years") if meta is not None else "not recorded"
        raise HTTPException(status_code=400, detail=(
            "Functional unit 'per year' divides a whole-life impact by the years the "
            "run was scaled to, so the run needs years entered (Stage amounts, Custom, "
            f"Years). This run used '{used}': its use phase is not scaled by a number "
            "of years, so dividing it would be wrong. Enter the years and recompute, "
            "or use 'as computed'."
        ))
    lifetime = years
    if lifetime < 1:
        raise HTTPException(status_code=400, detail=f"The years must be at least 1, got {lifetime:g}.")
    from mapper.api.lca import _load_and_splice_archetype
    from mapper.api.parameters import _table_for
    from mapper.core.aesa_impact_basis import annualise, lifetime_division_rows

    arc = _load_and_splice_archetype(sp.archetype_id)
    try:
        values = _table_for(_current_project()).resolve_all(sp.parameter_scenario)
    except Exception:
        values = {}
    rows = lifetime_division_rows(arc.bom, lifetime, meta.lifetime_param, values)
    if rows:
        shown = ", ".join(rows[:5]) + (f" and {len(rows) - 5} more" if len(rows) > 5 else "")
        raise HTTPException(status_code=400, detail=(
            f"'{arc.name}' already divides by the lifetime ({lifetime:g} yr) in its own "
            f"BOM ({shown}), so its impact is per year already. Dividing again would "
            "under-report it. Use 'as computed' with a 1-year run."
        ))
    return annualise(impact, lifetime), lifetime


# ─── Sharing Presets (global) ────────────────────────────────────────────────


@router.get("/sharing-presets", response_model=list[SharingPreset])
async def get_sharing_presets() -> list[SharingPreset]:
    raw = sharing_preset_storage.load_all()
    out: list[SharingPreset] = []
    for r in raw:
        try:
            out.append(SharingPreset(**r))
        except Exception:
            continue
    return out


@router.get("/sharing-presets/{preset_id}", response_model=SharingPreset)
async def get_sharing_preset(preset_id: str) -> SharingPreset:
    raw = sharing_preset_storage.load(preset_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found")
    return SharingPreset(**raw)


@router.post("/sharing-presets", response_model=SharingPreset)
async def post_sharing_preset(body: SharingPresetCreate) -> SharingPreset:
    now = datetime.now(timezone.utc).isoformat()
    preset = SharingPreset(
        id=uuid.uuid4().hex,
        name=body.name,
        description=body.description,
        built_in=False,
        principles=body.principles,
        category_assignments=body.category_assignments,
        chain=body.chain,
        created_at=now,
        updated_at=now,
    )
    sharing_preset_storage.save(preset.model_dump())
    return preset


@router.put("/sharing-presets/{preset_id}", response_model=SharingPreset)
async def put_sharing_preset(preset_id: str, body: SharingPresetCreate) -> SharingPreset:
    if sharing_preset_storage.is_built_in(preset_id):
        raise HTTPException(
            status_code=400,
            detail="Built-in presets are read-only. Duplicate the preset to customize it.",
        )
    existing = sharing_preset_storage.load(preset_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found")
    updated = SharingPreset(
        id=preset_id,
        name=body.name,
        description=body.description,
        built_in=False,
        principles=body.principles,
        category_assignments=body.category_assignments,
        chain=body.chain,
        created_at=existing.get("created_at") or datetime.now(timezone.utc).isoformat(),
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    sharing_preset_storage.save(updated.model_dump())
    return updated


@router.delete("/sharing-presets/{preset_id}")
async def delete_sharing_preset(preset_id: str) -> dict:
    if sharing_preset_storage.is_built_in(preset_id):
        raise HTTPException(status_code=400, detail="Built-in presets cannot be deleted.")
    if not sharing_preset_storage.delete(preset_id):
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found")
    return {"deleted": True}


@router.post("/sharing-presets/{preset_id}/duplicate", response_model=SharingPreset)
async def post_duplicate_preset(preset_id: str, body: dict | None = None) -> SharingPreset:
    """Duplicate any preset (including built-ins) into a new editable one."""
    raw = sharing_preset_storage.load(preset_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found")
    src = SharingPreset(**raw)
    new_name = (body or {}).get("name") or f"{src.name} (copy)"
    now = datetime.now(timezone.utc).isoformat()
    dup = SharingPreset(
        id=uuid.uuid4().hex,
        name=new_name,
        description=src.description,
        built_in=False,
        principles=list(src.principles),
        category_assignments=list(src.category_assignments),
        chain=src.chain.model_copy(deep=True),
        created_at=now,
        updated_at=now,
    )
    sharing_preset_storage.save(dup.model_dump())
    return dup


# ─── Downscaling chain (convenience: read / update the chain on a preset) ────


@router.get("/downscaling-chain/{preset_id}", response_model=DownscalingChain)
async def get_downscaling_chain(preset_id: str) -> DownscalingChain:
    raw = sharing_preset_storage.load(preset_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found")
    return SharingPreset(**raw).chain


@router.put("/downscaling-chain/{preset_id}", response_model=SharingPreset)
async def put_downscaling_chain(preset_id: str, chain: DownscalingChain) -> SharingPreset:
    if sharing_preset_storage.is_built_in(preset_id):
        raise HTTPException(
            status_code=400,
            detail="Built-in presets are read-only. Duplicate the preset first.",
        )
    raw = sharing_preset_storage.load(preset_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found")
    preset = SharingPreset(**raw).model_copy(update={
        "chain": chain,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    sharing_preset_storage.save(preset.model_dump())
    return preset


# ─── Sharing-preset xlsx endpoints: RETIRED ──────────────────────────────────
#
# GET /sharing/template, GET /sharing/export/{id} and POST /sharing/import were
# removed once the AESACFG trio below superseded them: those carried only the
# sharing preset, while section (2) also holds the boundary set, method -> PB
# mapping and carbon budget, so a preset-only workbook could not round-trip the
# section. Nothing in the app called them after the UI buttons were widened.
#
# `_build_sharing_workbook` / `_parse_sharing_workbook` are NOT dead: the
# AESACFG builder and parser both delegate to them for the preset half.

# ─── Whole-configuration xlsx (AESACFG): template / export / import ──────────
#
# These supersede the preset-only /sharing/* trio for the UI. Filenames use the
# AESACFG domain token: "AESA" is already the results export, and these carry a
# configuration, not results.


def _config_filename(name: str) -> str:
    return en.export_name("AESA-config", name, ext="xlsx", fallback="AESA")


# GET /config/template was removed once the export stopped requiring a saved
# configuration (its body is AESAConfigurationCreate, so an unsaved draft
# exports fine). A fresh draft is seeded from the built-in defaults, so
# exporting from a clean start yields what the template was for: the two files
# were built by the SAME `_build_sharing_workbook(..., include_instructions=True)`
# call and differed in exactly two cells — the export additionally recording
# `sharing_preset_id` provenance, and carrying `budget_basis = CO2e_GHG` where
# the template still said CO2. The CO2e basis is the correct one: it keeps the
# budget (denominator) scope-consistent with the all-GHG GWP100 numerator,
# which is the reason the conversion exists at all. Instructions and Reference
# are byte-identical in both, so nothing was lost with the route.


@router.post("/config/export")
async def post_config_export(body: AESAConfigurationCreate) -> Response:
    """Write the CURRENT configuration out, ready to re-import or hand on.

    Takes ``AESAConfigurationCreate``, not ``AESAConfiguration``: the latter
    requires ``id`` and ``created_at``, which the server assigns when a config
    is SAVED. The sidebar exports the live draft, which has neither — so
    requiring them made the button 422 for every unsaved configuration, which
    is most of them. Nothing in the workbook derives from either field; the
    export reads name, boundary set, sharing snapshot, method mapping and
    carbon budget only.
    """
    preset = body.sharing or build_default_sharing_preset()
    bundle = AESAConfigBundle(
        boundary_set_id=body.boundary_set_id,
        sharing_preset_id=body.sharing_preset_id,
        sharing=preset,
        method_mapping=body.method_mapping,
        carbon_budget=body.carbon_budget,
    )
    wb = _build_sharing_workbook(preset, include_instructions=True, bundle=bundle)
    # kind="round_trip": MApper reads this file back. A demo-project warning
    # row would sit above the header row and the importer would reject the very
    # file we just exported. A settings workbook carries no fictional
    # measurements — only configuration — so the DEMO_ filename prefix is the
    # appropriate marker. Regression: test_demo_stamped_export_still_imports.
    return excel_response(wb, _config_filename(body.name), kind="round_trip")


@router.post("/config/import", response_model=AESAConfigBundle)
async def post_config_import(
    file: UploadFile = File(...),
    save_as_preset: str | None = None,
) -> AESAConfigBundle:
    """Parse + validate a workbook and RETURN the bundle. Applies nothing.

    Applying is the caller's move, behind the inline confirm dialog — this is
    destructive to the active configuration, so the server does not decide it.
    Everything is validated first; any failure rejects the whole import.

    ``save_as_preset`` additionally persists the preset half under that name.
    ``method_mapping`` is NOT written to it — that field is config-level and has
    no home on SharingPreset (see AESAConfigBundle.to_preset).
    """
    content = await file.read()
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Cannot read xlsx: {e}") from e

    try:
        bundle = _parse_aesa_config_workbook(wb, file.filename or "Imported configuration")
    except ImportRejected as e:
        raise HTTPException(
            status_code=400,
            detail={"error": "import_rejected", "errors": e.errors},
        ) from e
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": "import_rejected",
                    "errors": [{"sheet": "-", "field": "-", "error": str(e)}]},
        ) from e

    if save_as_preset:
        now = datetime.now(timezone.utc).isoformat()
        preset = bundle.to_preset(save_as_preset).model_copy(update={
            "id": uuid.uuid4().hex, "created_at": now, "updated_at": now,
        })
        sharing_preset_storage.save(preset.model_dump())

    return bundle


# ─── Export ──────────────────────────────────────────────────────────────────


def _aesa_export_workbook(body: AESAExportRequest) -> tuple["Workbook", str]:
    """The AESA workbook and its filename, shared by both export routes.

    A single-product run has no DSM system (``mfa_system_id`` empty), so the
    system is looked up only when one is named. Requiring it made every
    single-product export a 404.
    """
    config = body.config
    from mapper.api.bom import contributing_subsystem_names

    sys_def = None
    if config.mfa_system_id:
        try:
            sys_def = _get_system(config.mfa_system_id)
        except HTTPException:
            sys_def = None
    name = sys_def.name if sys_def is not None else (body.source_name or "single-product")
    wb = _build_aesa_workbook(config, body.result, name)

    # Shared scheme. Each SR row carries the aggregated ``impact_by_cohort``
    # (the Sala numerator is ``yr.total_impact``, which SUMS primary + every
    # subsystem), so a contributing dependent subsystem is present as a
    # ``<sub_id>::`` cohort key. Route those keys through the SAME gatherer LCA
    # and pLCA use, so all three filenames name the subsystem identically.
    sub_names: list[str] = []
    if sys_def is not None:
        sub_names = contributing_subsystem_names(
            (ck for sr in body.result.results for ck in sr.impact_by_cohort),
            config.mfa_system_id, _current_project(),
        )
    years = [y.year for y in body.result.summary_by_year] or [
        sr.year for sr in body.result.results
    ]
    return wb, en.export_name(
        "AESA", name, extra_subs=len(sub_names), ext="xlsx", fallback="single-product",
        params=[body.selection, en.year_span(years)],
    )


@router.post("/export")
async def post_export(body: AESAExportRequest) -> Response:
    wb, filename = _aesa_export_workbook(body)
    return excel_response(wb, filename, kind="data")


@router.post("/export/save", response_model=AESAExportSaveResponse)
async def post_export_save(body: AESAExportRequest) -> AESAExportSaveResponse:
    """Build the same workbook and WRITE it to ~/Downloads, returning the path.

    Used by the packaged app. Same mechanism as ``/system/logs/save``: the
    backend writes the file and the UI says where it went. (The export's
    no-op was the UI's early return and the 404 on a missing DSM system, not
    the blob download, which works there for other exports.)
    """
    from mapper.api.cohort_export import excel_bytes
    from mapper.api.system import save_to_downloads
    from mapper.core.log_config import LOG_DIR

    wb, filename = _aesa_export_workbook(body)
    data, filename = excel_bytes(wb, filename, kind="data")
    target = save_to_downloads(data, filename, fallback_dir=LOG_DIR)
    return AESAExportSaveResponse(path=str(target), bytes=len(data))


def quantity_unit(unit: str | None) -> str:
    """A boundary unit without its per-year suffix: "kg CO2 eq/yr" -> "kg CO2 eq".
    Same rule as the frontend's ``quantityUnit``."""
    return re.sub(r"\s*/\s*(yr|year|a)\s*$", "", unit or "", flags=re.IGNORECASE).strip()


def impact_unit(unit: str | None, result: AESAComputeResult) -> str:
    """The unit of an IMPACT under the result's basis. SR rows carry the
    boundary's unit, which is per year; printed beside a whole-life impact it
    claimed a per-year figure the number is not."""
    q = quantity_unit(unit)
    if result.impact_basis == "per_year" and result.lifetime_years:
        return f"{q}/yr"
    return f"{q} per functional unit"


def impact_basis_label(result: AESAComputeResult) -> str:
    """What one impact value in this result is per. Shared by every export
    surface so the wording cannot drift between sheets."""
    if result.impact_basis == "per_year" and result.lifetime_years:
        return f"per year: whole-life impact / {result.lifetime_years:g} yr"
    return "per functional unit, as computed (not annualised)"


def _aesa_method_provenance(config: AESAConfiguration, result: AESAComputeResult):
    """The impact methods behind the SRs: the mapped tuple of each boundary the
    result reports, in the result's own order."""
    reported = list(dict.fromkeys(r.pb_id for r in result.results))
    mapped = [m.method_tuple for pb in reported for m in config.method_mapping if m.pb_id == pb]
    return _mprov_mod.describe_methods(mapped, limits=result.known_limits)


def _build_aesa_workbook(
    config: AESAConfiguration, result: AESAComputeResult, system_name: str,
) -> Workbook:
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="064E3B")
    num_fmt = "0.000E+00"
    _mprov = _aesa_method_provenance(config, result)

    # ── Budget basis, resolved ONCE for the whole workbook (B1) ──────────────
    # Every carbon-budget label AND value in this file follows the basis, so a
    # reader never sees a CO2-basis magnitude sitting beside a CO2e one. The
    # chain columns on "Impacts vs SOS" already did this; the Carbon Budget
    # sheet, the Summary line and the Methodology line did not, and wrote the
    # raw CO2 scalar under a "Gt CO2" (or bare "Gt") label next to the CO2e
    # series compute had actually run on — reading as a remaining budget larger
    # than its own initial budget.
    #
    # `_cb` is the engine's own `with_basis_applied()` copy: identity under the
    # CO2 basis (no drift) and the exact pair the SR rows were computed from
    # under CO2e.
    _co2e = (config.carbon_budget is not None
             and config.carbon_budget.budget_basis == "CO2e_GHG"
             and config.carbon_budget.co2e_ratio() is not None)
    _unit = "CO2e" if _co2e else "CO2"
    _cb = (config.carbon_budget.with_basis_applied()
           if config.carbon_budget is not None else None)

    wb = Workbook()
    wb.remove(wb.active)

    def _autosize(ws) -> None:
        for col_idx, col_cells in enumerate(ws.columns, start=1):
            widest = 0
            for cell in col_cells:
                v = cell.value
                if v is None:
                    continue
                widest = max(widest, min(60, len(str(v))))
            ws.column_dimensions[get_column_letter(col_idx)].width = max(12, widest + 2)

    def _style_header(ws) -> None:
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

    # ── Summary ──
    ws = wb.create_sheet("Summary")
    ws.append(["System", system_name])
    ws.append(["AESA Configuration", config.name])
    ws.append(["Boundary Set", config.boundary_set_id])
    ws.append(["Impact source", impact_source_label(config, result)])
    ws.append(list(_mprov.meta_row()))
    # What the impact (SR numerator) is per, beside what the SOS is per. They
    # must match for the SR to mean anything, so the export states both.
    ws.append(["Impact basis (functional unit)", impact_basis_label(result)])
    ws.append(["Allocated SOS basis", "per year"])
    # Patch 5AS — metadata header so an exported workbook is self-describing.
    ws.append(["DSM scenario", config.dsm_scenario_id or "(active)"])
    # Patch 5AT — modern sharing-preset configs have multi_d=None; only emit
    # the legacy Layer-2 row when the 2-layer Multi-D config is present.
    if config.multi_d is not None:
        ws.append(["Layer 2 (sector share)", config.multi_d.layer2_sector_share])
    if _cb is not None:
        ws.append(["Carbon budget",
                   f"{_cb.budget_source} · {_cb.initial_budget_gt} Gt {_unit}"])
        ws.append(["Budget basis", config.carbon_budget.budget_basis])
        ws.append(["SSP scenario", _cb.ssp_scenario])
        ws.append(["Budget horizon", f"{_cb.start_year}–{_cb.end_year}"])
    if result.matrix:
        ws.append(["Sensitivity",
                   f"{len(result.case_axis)} case(s) x {len(result.sharing_axis)} sharing choice(s); "
                   "each SR difference is against Base under the same sharing "
                   "(Base's own sharing variants against the base chain)"])
        ws.append(["CASES", "What differs from Base (parameter values; one LCA rerun each)"])
        for a in result.case_axis:
            ws.append([f"Case: {a.label}", " · ".join(a.definition)])
        ws.append(["SHARING", "What differs from the base chain (no LCA rerun)"])
        for a in result.sharing_axis:
            ws.append([f"Sharing: {a.label}", " · ".join(a.definition)])
    else:
        _cases = list(result.cases) or [
            AESACase(id=f"sharing:{p}", kind="sharing", label=f"Sharing: {p}")
            for p in (result.sensitivity or {})
        ]
        ws.append(["Sensitivity", f"{len(_cases)} case(s) beside the base" if _cases else "base only"])
        if _cases:
            # The case definitions: what each case changes from the base.
            ws.append(["SENSITIVITY CASES", "What differs from the base"])
            for c in _cases:
                ws.append([c.label, " · ".join(c.definition) if c.definition else ""])
    ws.append([])
    hdr_row = ws.max_row + 1
    ws.append(["Year", "Safe", "Zone of Uncertainty", "High Risk", "Assessed"])
    for cell in ws[hdr_row]:
        cell.font = header_font
        cell.fill = header_fill
    for y in result.summary_by_year:
        ws.append([y.year, y.safe, y.zone_of_uncertainty, y.high_risk, y.total_assessed])
    _autosize(ws)

    # ── Sustainability Ratios (matrix) ──
    ws = wb.create_sheet("Sustainability Ratios")
    pb_ids: list[str] = []
    pb_names: dict[str, str] = {}
    seen = set()
    for r in result.results:
        if r.pb_id not in seen:
            seen.add(r.pb_id)
            pb_ids.append(r.pb_id)
            pb_names[r.pb_id] = r.pb_name
    years_sorted = sorted({r.year for r in result.results})
    ws.append(["Year", *[pb_names[p] for p in pb_ids]])
    _style_header(ws)
    sr_lookup: dict[tuple[int, str], float] = {
        (r.year, r.pb_id): r.sr for r in result.results
    }
    for y in years_sorted:
        ws.append([y, *[sr_lookup.get((y, p), "") for p in pb_ids]])
    for row in ws.iter_rows(min_row=2, min_col=2):
        for cell in row:
            cell.number_format = "0.000"
    ws.freeze_panes = "A2"
    _autosize(ws)

    # ── Impacts vs SOS (long-form) ──
    ws = wb.create_sheet("Impacts vs SOS")
    # Patch 5AS — each per-year, per-indicator row now carries the numbers
    # behind the SR timeline: system impact (numerator), assigned SOS share
    # (denominator), SR, the total system share, and — for climate (cumulative)
    # — the allocation chain (global remaining budget → per-year global
    # allocation → × system share = allocated SOS). All read from the
    # authoritative result row; nothing recomputed in the export.
    # Patch 2d — relabel the carbon-budget chain columns as CO2e when the
    # budget basis is CO2e/GHG (the values are CO2e-scaled by compute). CO2
    # basis (default) keeps the original "(Gt)" / "(Gt/yr)" labels — no drift.
    # `_co2e` is resolved once at the top of this builder. The CO2-basis labels
    # keep their historical bare "(Gt)" / "(Gt/yr)" form — no drift.
    _rem_lbl = "Remaining Budget (Gt CO2e)" if _co2e else "Remaining Budget (Gt)"
    _alloc_lbl = "Global Allocation (Gt CO2e/yr)" if _co2e else "Global Allocation (Gt/yr)"
    ws.append([
        "Year", "PB ID", "PB Name", "EF Indicator", "Method",
        "Impact", "Allocated SOS", "SR", "Zone",
        "Principle", "L1 Factor", "L2 Factor", "Boundary Type", "Unit",
        "System Share", _rem_lbl, _alloc_lbl,
        # Appended, never inserted: readers address these columns by header
        # AND by position. What each number is per, so a per-FU impact beside
        # a per-year SOS cannot pass unnoticed.
        "Impact basis", "SOS basis",
    ])
    _impact_basis = impact_basis_label(result)
    _style_header(ws)
    for r in result.results:
        ws.append([
            r.year, r.pb_id, r.pb_name, r.ef_indicator, r.method_label,
            r.impact, r.allocated_sos, r.sr, r.zone,
            r.sharing_principle, r.sharing_factor_l1, r.sharing_factor_l2,
            r.boundary_type, impact_unit(r.unit, result),
            r.total_sharing_factor, r.remaining_budget_gt, r.global_allocation_gt,
            _impact_basis, f"per year ({quantity_unit(r.unit)}/yr)",
        ])
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=7):
        for cell in row:
            cell.number_format = num_fmt
    for row in ws.iter_rows(min_row=2, min_col=8, max_col=8):
        for cell in row:
            cell.number_format = "0.000"
    for row in ws.iter_rows(min_row=2, min_col=15, max_col=15):  # System Share
        for cell in row:
            cell.number_format = num_fmt
    for row in ws.iter_rows(min_row=2, min_col=16, max_col=17):  # Gt columns
        for cell in row:
            if cell.value is not None:
                cell.number_format = "0.00"
    ws.freeze_panes = "A2"
    _autosize(ws)

    # ── By Fuel Type (cohort breakdown) ──
    #
    # The Cohort column carries the dim values joined by "|", NOT the
    # space-joined form the charts show. That is deliberate and it is about
    # LOSSLESSNESS, not house style: dim values contain spaces ("CNG Station",
    # "Public AC Charger"), so the chart's "CNG Station Large" cannot be split
    # back -- it could be two dims or three. The pipe can.
    #
    # The "By cohort" sheet (cohort_export.py) splits the same key into one
    # column PER DIM, which is the better shape. This sheet cannot: it has no
    # CohortResolver in scope -- which is exactly why it used to write the raw
    # `<owner id>::` key -- and acquiring one means threading the system,
    # mapping, subsystem and dimension context into the AESA export. That is a
    # sheet-SHAPE change, so it is its own change, not a rider on a leak fix.
    ws = wb.create_sheet("By Fuel Type")
    ws.append(["Year", "PB", 'Cohort (dims joined by "|")', "Impact"])
    _style_header(ws)
    # Stripped, like every other sheet writer. This one had no CohortResolver
    # in scope and wrote the raw `<owner id>::<cohort>` key into the cell.
    for r in result.results:
        for cohort, val in r.impact_by_cohort.items():
            ws.append([r.year, r.pb_name, strip_cohort_prefix(cohort), val])
    for row in ws.iter_rows(min_row=2, min_col=4, max_col=4):
        for cell in row:
            cell.number_format = num_fmt
    ws.freeze_panes = "A2"
    _autosize(ws)

    # ── Multi-D Configuration ──
    # Patch 5AT — legacy 2-layer Multi-D sheet; skipped entirely for modern
    # sharing-preset configs (multi_d=None). The sharing chain is documented by
    # the preset itself elsewhere; this sheet is for the legacy config shape.
    if config.multi_d is not None:
        ws = wb.create_sheet("Multi-D Configuration")
        ws.append(["PB ID", "Principle", "Justification", "System Value", "Global Value"])
        _style_header(ws)
        for pb_id, sp in config.multi_d.layer1.items():
            ws.append([
                pb_id, sp.principle, sp.justification,
                sp.system_value, sp.global_value,
            ])
        ws.append([])
        ws.append(["Layer 2 sector share", config.multi_d.layer2_sector_share])
        ws.append(["Layer 2 source", config.multi_d.layer2_source])
        _autosize(ws)

    # ── Carbon Budget ──
    if config.carbon_budget is not None:
        ws = wb.create_sheet("Carbon Budget")
        # B1 — the WHOLE sheet follows the basis, label AND value, exactly as
        # the Impacts-vs-SOS chain columns already did.
        #
        # It used to write the RAW config: "Initial budget (Gt CO2) = 1150.0"
        # while the sibling sheet, reading the same run's engine output, said
        # "Remaining Budget (Gt CO2e) = 1707.2". Both cells were individually
        # correct — one is the pre-basis CO2 scalar, the other the CO2e-scaled
        # series compute actually ran on — but side by side in one workbook they
        # read as a remaining budget exceeding its own initial budget. These
        # files get attached to papers.
        #
        # `with_basis_applied()` is the engine's own scaling (identity under the
        # CO2 basis, so no drift there), which also makes this sheet's per-year
        # remaining-budget column agree with `remaining_budget_gt` on the SR
        # rows instead of silently differing by the factor.
        cb = _cb
        ws.append([f"Initial budget (Gt {_unit})", cb.initial_budget_gt])
        ws.append(["Source", cb.budget_source])
        ws.append(["SSP scenario", cb.ssp_scenario])
        ws.append(["Start year", cb.start_year])
        ws.append(["End year", cb.end_year])
        ws.append(["Budget basis", config.carbon_budget.budget_basis])
        if _co2e:
            # The pre-basis figure is kept, explicitly labelled, so the CO2e
            # number stays traceable to the published AR6 CO2 budget it came
            # from rather than appearing as an unsourced magnitude.
            ws.append(["CO2->CO2e factor", config.carbon_budget.co2e_ratio()])
            ws.append(["Initial budget before conversion (Gt CO2)",
                       config.carbon_budget.initial_budget_gt])
        ws.append([])
        _hdr_row = ws.max_row + 1
        ws.append([
            "Year",
            f"Projected global {_unit} (Gt)",
            f"Remaining budget (Gt {_unit})",
            f"Annual global allocation (Gt {_unit})",
        ])
        for row in ws.iter_rows(min_row=_hdr_row, max_row=_hdr_row):
            for cell in row:
                cell.font = header_font
                cell.fill = header_fill
        for y in range(cb.start_year, cb.end_year + 1):
            ws.append([
                y,
                cb.projected_emissions.get(y, 0.0),
                cb.remaining_budget(y),
                cb.annual_global_allocation(y),
            ])
        _autosize(ws)

    # ── Sensitivity (if run) ──
    # The case x sharing matrix when present: one column group per cell, each
    # header naming its case AND its sharing, the difference taken against Base
    # under the SAME sharing (Base's own sharing variants: against the base
    # chain). A result made before the matrix (only ``cases``, or only
    # ``sensitivity``) is read as its cases so old sessions still export.
    cells = _sensitivity_cells(result)
    if len(cells) > 1:
        acr: dict[str, str] = {}
        bset = load_boundary_sets().get(config.boundary_set_id)
        if bset is not None:
            acr = {k: (b.conventional_acronym or "") for k, b in bset.boundaries.items()}
        by_cell = {(c["case"], c["sharing"]): {(r.year, r.pb_id): r for r in c["results"]} for c in cells}
        base = by_cell[("base", "base")]
        others = [c for c in cells if (c["case"], c["sharing"]) != ("base", "base")]

        def _ref(c: dict) -> tuple[str, str]:
            return ("base", c["sharing"]) if c["case"] != "base" else ("base", "base")

        def _name(case_label: str, sharing_label: str) -> str:
            return f"Case {case_label} × Sharing {sharing_label}"

        labels = {(c["case"], c["sharing"]): _name(c["case_label"], c["sharing_label"]) for c in cells}
        ws = wb.create_sheet("Sensitivity")
        head = ["Year", "PB ID", "Impact category", "Abbreviation", "Base SR", "Base zone"]
        for c in others:
            name = labels[(c["case"], c["sharing"])]
            head += [f"{name}: SR", f"{name}: ΔSR vs {labels[_ref(c)]}", f"{name}: zone"]
        ws.append(head)
        _style_header(ws)
        for key in sorted(base):
            b = base[key]
            row = [b.year, b.pb_id, b.pb_name, acr.get(b.pb_id, ""), b.sr, b.zone]
            for c in others:
                v = by_cell[(c["case"], c["sharing"])].get(key)
                ref = by_cell.get(_ref(c), {}).get(key)
                sr = v.sr if v else None
                delta = (sr - ref.sr) if (sr is not None and ref is not None and ref.sr is not None) else None
                row += [sr, delta, v.zone if v else None]
            ws.append(row)
        for row in ws.iter_rows(min_row=2, min_col=5):
            for cell in row:
                if isinstance(cell.value, float):
                    cell.number_format = "0.000"
        ws.freeze_panes = "C2"
        _autosize(ws)

        ws = wb.create_sheet("Sensitivity (long)")
        ws.append(["Case", "Sharing", "Year", "PB", "SR", "Zone", "Allocated SOS",
                   "Difference against", "ΔSR"])
        _style_header(ws)
        for c in cells:
            ref_key = _ref(c)
            refs = by_cell.get(ref_key, {})
            is_base = (c["case"], c["sharing"]) == ("base", "base")
            for r in c["results"]:
                ref = refs.get((r.year, r.pb_id))
                delta = (None if is_base or r.sr is None or ref is None or ref.sr is None
                         else r.sr - ref.sr)
                ws.append([c["case_label"], c["sharing_label"], r.year, r.pb_name, r.sr, r.zone,
                           r.allocated_sos, "" if is_base else labels[ref_key], delta])
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
            for cell in row:
                cell.number_format = "0.000"
        for row in ws.iter_rows(min_row=2, min_col=9, max_col=9):
            for cell in row:
                cell.number_format = "0.000"
        for row in ws.iter_rows(min_row=2, min_col=7, max_col=7):
            for cell in row:
                cell.number_format = num_fmt
        ws.freeze_panes = "A2"
        _autosize(ws)

    # ── Methodology Notes ──
    ws = wb.create_sheet("Methodology")
    ws.append(["Field", "Value"])
    _style_header(ws)
    ws.append(["Configuration", config.name])
    ws.append(["Boundary set", config.boundary_set_id])
    ws.append(["Impact source", impact_source_label(config, result)])
    ws.append(list(_mprov.meta_row()))
    # Patch 5AT — legacy Multi-D rows only when multi_d is present (None for
    # sharing-preset configs).
    if config.multi_d is not None:
        ws.append(["Layer 2 (grandfathering)", f"{config.multi_d.layer2_sector_share} · {config.multi_d.layer2_source}"])
        principles = sorted({sp.principle for sp in config.multi_d.layer1.values()})
        ws.append(["Layer 1 principles used", ", ".join(principles)])
    if _cb is not None:
        ws.append(["Carbon budget",
                   f"{_cb.initial_budget_gt} Gt {_unit} · {_cb.budget_source}"])
        ws.append(["Budget basis", config.carbon_budget.budget_basis])
        if _co2e:
            ws.append([
                "CO2->CO2e conversion",
                f"×{config.carbon_budget.co2e_ratio()} · "
                f"{config.carbon_budget.co2e_conversion.source}",
            ])
        ws.append(["SSP scenario", _cb.ssp_scenario])
    ws.append(["Missing PB categories",
               ", ".join(result.missing_categories) if result.missing_categories else "none"])
    ws.append(["Uncertainty", "Deterministic. Monte Carlo planned for v1.1"])
    _autosize(ws)

    # One status per boundary, in the result's own order: AESA inherits the
    # impact result's coverage through the method -> PB mapping.
    from mapper.core.coverage_export import CoverageEntry, finalize_coverage
    pbs = list(dict.fromkeys((r.pb_id, r.pb_name) for r in result.results))
    finalize_coverage(wb, [CoverageEntry(None, result.coverage_gaps, pbs, aesa=True)])
    _mprov_mod.add_method_sheet(wb, _mprov)
    return wb


# ─── Sharing preset xlsx (template / export / import helpers) ────────────────


_SHARING_HEADER_FONT = Font(bold=True, color="FFFFFF")
_SHARING_HEADER_FILL = PatternFill("solid", fgColor="064E3B")


def _style_sharing_header(ws) -> None:
    for cell in ws[1]:
        cell.font = _SHARING_HEADER_FONT
        cell.fill = _SHARING_HEADER_FILL
        cell.alignment = Alignment(horizontal="center")


def _autosize_sharing(ws) -> None:
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        widest = 0
        for cell in col_cells:
            v = cell.value
            if v is None:
                continue
            widest = max(widest, min(60, len(str(v))))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, widest + 2)


def _build_sharing_workbook(
    preset: SharingPreset,
    include_instructions: bool = True,
    *,
    bundle: "AESAConfigBundle | None" = None,
) -> Workbook:
    """Serialise a section-(2) configuration to xlsx.

    ``bundle`` carries the config-level half (boundary set, method mapping,
    carbon budget). When omitted the workbook degrades to the preset-only
    shape it had before, so the older sharing-preset callers keep working.
    """
    wb = Workbook()
    wb.remove(wb.active)

    # Sheet 0: Configuration — the single-value settings. First sheet because
    # it is what a reader wants to see first: which boundary set, which preset.
    if bundle is not None:
        ws = wb.create_sheet("Configuration")
        ws.append(["Setting", "Value", "Notes"])
        _style_sharing_header(ws)
        for row in [
            ["boundary_set_id", bundle.boundary_set_id,
             "Planetary-boundary set. Valid ids on the Reference sheet."],
            ["sharing_preset_id", bundle.sharing_preset_id or "",
             "Bookmark to the preset this was cloned from. Compute ignores it."],
            ["preset_name", preset.name, "Name of the carrying-capacity template."],
            ["preset_description", preset.description, ""],
        ]:
            ws.append(row)
        _autosize_sharing(ws)

    # Sheet 1: Principles
    ws = wb.create_sheet("Principles")
    ws.append(["Principle ID", "Name", "Description"])
    _style_sharing_header(ws)
    for p in preset.principles:
        ws.append([p.id, p.name, p.description])
    _autosize_sharing(ws)

    # Sheet 2: Category Assignments
    ws = wb.create_sheet("Category Assignments")
    ws.append(["PB ID", "Principle ID", "Justification"])
    _style_sharing_header(ws)
    for a in preset.category_assignments:
        ws.append([a.pb_id, a.principle_id, a.justification])
    _autosize_sharing(ws)

    # Sheet 3: Downscaling Chain
    ws = wb.create_sheet("Downscaling Chain")
    ws.append(["Layer", "Name", "Mode", "Fixed Principle", "Description"])
    _style_sharing_header(ws)
    for layer in preset.chain.layers:
        ws.append([
            layer.layer_number, layer.name, layer.principle_mode,
            layer.fixed_principle or "", layer.description,
        ])
    _autosize_sharing(ws)

    # Sheet 4: Sharing Data
    ws = wb.create_sheet("Sharing Data")
    # "Resolution" is written on every row rather than only where it differs
    # from the default: a user editing this sheet should be able to see the
    # mode without consulting the Instructions to learn that blank means step.
    # The import maps blank -> step, so workbooks exported before the column
    # existed still load (see _parse_aesa_config_workbook).
    ws.append(["Layer", "Principle", "System Value", "Global Value", "Year",
               "Resolution", "Source"])
    _style_sharing_header(ws)
    for layer in preset.chain.layers:
        for principle_id, years in layer.data.items():
            mode = layer.resolution_for(principle_id)
            # The Source column has existed since this sheet did, and was
            # written as "" until provenance was carried on the layer. It is
            # per (layer, principle) and repeated on every year row of that
            # series, for the same reason Resolution is: the sheet is
            # row-shaped, and a user reading one row should not have to find
            # the first row of the series to learn where the number came from.
            src = layer.sources.get(principle_id, "")
            for year, pair in sorted(years.items()):
                sys_val, glob_val = pair
                ws.append([layer.layer_number, principle_id, sys_val, glob_val,
                           year, mode, src])
    _autosize_sharing(ws)

    # Sheet: Method -> PB mapping. CONFIG-LEVEL — this has no home on
    # SharingPreset, so it is only written when a bundle is supplied.
    if bundle is not None:
        ws = wb.create_sheet("Method Mapping")
        ws.append(["Method Tuple", "PB ID", "Conversion Factor"])
        _style_sharing_header(ws)
        for m in bundle.method_mapping:
            # The tuple is joined with " | " because a method name can itself
            # contain commas ("climate change, GWP100").
            ws.append([" | ".join(m.method_tuple), m.pb_id, m.conversion_factor])
        _autosize_sharing(ws)

    # Sheet: Carbon budget. Scalars as key/value, then the depletion pathway
    # as a year->Gt block, which is the shape a user actually edits.
    if bundle is not None:
        ws = wb.create_sheet("Carbon Budget")
        ws.append(["Setting", "Value", "Notes"])
        _style_sharing_header(ws)
        cb = bundle.carbon_budget
        if cb is None:
            ws.append(["(none)", "", "No carbon budget configured for this configuration."])
        else:
            for row in [
                ["initial_budget_gt", cb.initial_budget_gt,
                 "Gt CO2. ALWAYS the pre-basis figure; a CO2e_GHG basis is "
                 "applied at compute (x co2e_factor); it is not stored here."],
                ["budget_source", cb.budget_source, "e.g. IPCC AR6 1.5C 67th pct"],
                ["start_year", cb.start_year, ""],
                ["end_year", cb.end_year, ""],
                ["ssp_scenario", cb.ssp_scenario, "Valid pathways on the Reference sheet"],
                ["budget_basis", cb.budget_basis,
                 "CO2 or CO2e_GHG. CO2e_GHG scales the budget AND the pathway "
                 "below by co2e_factor, so the climate SR is divided by it and "
                 "the depletion year is unchanged."],
                ["provisional", "TRUE" if cb.provisional else "FALSE", ""],
            ]:
                ws.append(row)
            # co2e_conversion is a SOURCED input the schema refuses to
            # fabricate. Dropping it here would silently make a CO2e_GHG basis
            # inert on re-import, so it round-trips explicitly.
            conv = cb.co2e_conversion
            ws.append(["co2e_factor", round(conv.factor, 12) if conv else "",
                       "Sourced CO2->CO2e factor, DERIVED PER TEMPERATURE "
                       "TARGET (not per SSP): f = (m*x20 + b - C) / x25, with "
                       "the affine (m, b) and the offset C both fitted over the "
                       "AR6 category matching the target. Blank = none, which "
                       "makes a CO2e_GHG basis inert (compute rejects it rather "
                       "than fabricating a factor)."])
            ws.append(["co2e_kind", conv.kind if conv else "", ""])
            ws.append(["co2e_source", conv.source if conv else "",
                       "Names the affine and the offset set, each with the file "
                       "it is reproducible from."])
            ws.append([])
            ws.append(["Year", "Projected Emissions (Gt/yr)", ""])
            for year in sorted(cb.projected_emissions):
                # Rounded so the workbook is the exact value on the way back.
                # These come from interpolation, so the raw doubles carry
                # binary-repr noise (3.5999999999999996) that xlsx does not
                # preserve; 12 dp is far finer than Gt/yr data warrants and
                # makes export -> import -> export idempotent.
                ws.append([year, round(float(cb.projected_emissions[year]), 12), ""])
        _autosize_sharing(ws)

    # Sheet 5: Instructions
    if include_instructions:
        ws = wb.create_sheet("Instructions")
        rows = [
            ["AESA Sharing Preset: Template"],
            [""],
            ["This workbook defines a sharing preset: which principle applies to each"],
            ["impact category, how the downscaling chain is structured, and the data"],
            ["that parameterises each layer."],
            [""],
            ["Sheet: Principles"],
            ["  One row per sharing principle. 'Principle ID' is the short key referenced"],
            ["  elsewhere (e.g. EpC, IN, GDP). You may add custom principles."],
            [""],
            ["Sheet: Category Assignments"],
            ["  Maps each planetary boundary (PB ID) to a principle. Used by layers"],
            ["  whose Mode is 'category_specific'."],
            [""],
            ["Sheet: Downscaling Chain"],
            ["  Ordered list of layers (minimum 1)."],
            ["    Layer            : integer order (1, 2, 3, ...)."],
            ["    Name             : human-readable label."],
            ["    Mode             : 'category_specific' or 'fixed'."],
            ["    Fixed Principle  : required if Mode = 'fixed'."],
            [""],
            ["Sheet: Sharing Data"],
            ["  (Layer × Principle × Year) → (System Value, Global Value)."],
            ["  Factor = System Value / Global Value."],
            ["  One row per combination. If only one year is given for a principle"],
            ["  the engine uses it as constant across all years."],
            [""],
            ["  A TIME-VARYING SHARE: give the same principle several rows with"],
            ["  different years. Each year's row supplies that year's two values,"],
            ["  and the share is recomputed for every assessment year."],
            [""],
            ["  Resolution: how the years BETWEEN your rows are read. Set it per"],
            ["  principle; leave it blank for 'step'."],
            ["    step        : each value holds until the next year you supply."],
            ["    interpolate : a straight line is drawn between your years."],
            ["  Both CLAMP at the ends: years before your first row use the first"],
            ["  value, years after your last row use the last one. Nothing is ever"],
            ["  extrapolated beyond the data you gave."],
            [""],
            ["  Worked example, two rows for EpC on layer 1:"],
            ["    Layer 1 | EpC | 5,900,000 | 8,100,000,000 | 2025 | interpolate"],
            ["    Layer 1 | EpC | 6,400,000 | 9,700,000,000 | 2050 | interpolate"],
            ["  System and global are interpolated separately and then divided, so"],
            ["  2037 (48% of the way from 2025 to 2050) gives"],
            ["    (5,900,000 + 0.48 × 500,000) / (8,100,000,000 + 0.48 × 1.6e9)"],
            ["    = 6,140,000 / 8,868,000,000 = 6.923e-4."],
            ["  With 'step' instead, 2037 would give the 2025 share exactly"],
            ["  (5,900,000 / 8,100,000,000 = 7.284e-4) and 2038 would jump to the"],
            ["  2050 share. Which is right is a methodological choice, and it is"],
            ["  per principle: a population-based share (EpC) is a curve and wants"],
            ["  interpolate; a share anchored to a historical period (AR, acquired"],
            ["  rights) may be correct held flat."],
            [""],
            ["Allocated SOS formula"],
            ["  allocated_sos(pb, year) = PB_value × ∏ layer_factor(layer, pb, year)"],
        ]
        if bundle is not None:
            rows += [
                [""],
                ["Sheet: Configuration"],
                ["  Single-value settings: which planetary-boundary set this"],
                ["  configuration uses, and the template it was cloned from."],
                [""],
                ["Sheet: Method Mapping"],
                ["  Maps each LCA method to a planetary boundary. 'Method Tuple' is"],
                ["  joined with ' | ' because a method name can itself contain commas."],
                [""],
                ["Sheet: Carbon Budget"],
                ["  Budget scalars, then a Year -> Gt/yr depletion pathway. Leave the"],
                ["  sheet reading '(none)' for no carbon budget."],
                ["  initial_budget_gt and the pathway are ALWAYS in Gt CO2: the"],
                ["  published IPCC AR6 budget and its CO2 trajectory. They are not"],
                ["  rewritten when the basis changes."],
                ["  budget_basis = CO2e_GHG matches the budget to the EF v3.1 GWP100"],
                ["  impact, which counts all greenhouse gases. It multiplies BOTH the"],
                ["  budget and the pathway by co2e_factor at compute time, so the"],
                ["  climate-change Sustainability Ratio is divided by that factor and"],
                ["  the depletion year does not move. No other boundary is affected."],
                ["  co2e_factor is DERIVED PER TEMPERATURE TARGET, not per SSP:"],
                ["    f = (m*x20 + b - C) / x25"],
                ["  where x20 is the budget from 2020, x25 the budget from 2025, and"],
                ["  (m, b) and C are an affine and a 2020-2024 offset fitted over the"],
                ["  SAME AR6 scenario category as the target (C1+C2 for 1.5 C,"],
                ["  C3+C4 for 2 C). Editing co2e_factor by hand overrides that"],
                ["  derivation; the import reads this cell verbatim and never"],
                ["  recomputes. Leaving it blank makes a CO2e_GHG basis inert and"],
                ["  compute will reject it rather than assume a factor."],
                ["  Full derivation: mapper/data/aesa/co2e_ratio/README.md"],
                [""],
                ["Sheet: Reference (locked, read-only)"],
                ["  Valid values for every constrained field, generated from this"],
                ["  installation's own data, not a static list."],
                [""],
                ["NUMERIC PRECISION"],
                ["  Numbers are rounded to 12 decimal places when this workbook is"],
                ["  written. .xlsx stores numbers as ~15-significant-digit decimal"],
                ["  text, so a value cannot carry full float64 precision through a"],
                ["  spreadsheet. A cell here is therefore the canonical value of the"],
                ["  setting, NOT necessarily the exact in-memory figure it was"],
                ["  exported from (e.g. 3.6 where memory held 3.5999999999999996)."],
                ["  Importing this file back is exact: what you read is what applies."],
            ]
        for r in rows:
            ws.append(r)
        ws.column_dimensions["A"].width = 95

    # Reference — every constrained field's valid values, read from LIVE data
    # (boundary sets, AR6 budget options, SSP pathways) rather than hardcoded,
    # so it cannot drift from what the engine accepts. Locked read-only, same
    # as the subsystem cohort-mapping template.
    if bundle is not None:
        ref = wb.create_sheet("Reference")
        ref.append(["Field", "Valid value", "Detail"])
        _style_sharing_header(ref)

        for bs in load_boundary_sets().values():
            ref.append(["boundary_set_id", bs.id, f"{bs.name} · {bs.source}"])

        for pr in preset.principles:
            ref.append(["principle_id", pr.id, pr.name])

        ref.append(["principle_mode", "category_specific", "Layer resolves per impact category"])
        ref.append(["principle_mode", "fixed", "Layer uses one principle throughout"])

        # Sharing Data → Resolution. Blank is listed as its own row because
        # blank is what every workbook written before this column existed
        # carries, and a user needs to know it is valid rather than missing.
        ref.append(["resolution", "step",
                    "Default. Each value holds until the next year supplied."])
        ref.append(["resolution", "interpolate",
                    "Straight line between the years supplied."])
        ref.append(["resolution", "(blank)", "Same as step."])

        # AR6 temperature x probability combinations, as the engine serves them.
        # B7 — the BASE YEAR is derived from the budget data's own vintage, not
        # hardcoded. The magnitude beside it was already read from the file; a
        # literal "from 2025" next to a data-driven number is the shape that
        # goes stale silently on a re-baselining, in a sheet the user cannot
        # edit (it is locked read-only) and therefore cannot correct.
        _vintage = carbon_budget_vintage()
        for opt in load_carbon_budget_options():
            ref.append([
                "carbon_budget option",
                opt.get("id", ""),
                f"{opt.get('name', '')} · {opt.get('remaining_gt_from_2025', '')} Gt "
                f"from {_vintage.base_year} ({opt.get('source_budget', '')})",
            ])

        for ssp in load_ssp_trajectories():
            ref.append(["ssp_scenario", ssp.get("id", ""), ssp.get("name", "")])

        ref.append(["budget_basis", "CO2", "Default. No conversion applied."])
        ref.append(["budget_basis", "CO2e_GHG",
                    "Requires a sourced co2e_conversion; inert without one."])

        _autosize_sharing(ref)
        ref.protection.sheet = True  # locked / read-only

    return wb


def _norm_header(value) -> str:
    return str(value).strip().lower() if value is not None else ""


def _read_sheet_rows(ws) -> tuple[list[str], list[list]]:
    """Return (headers lowercased, data rows) ignoring fully-empty trailing rows.

    Skips a leading demo warning row if present. Workbooks exported from a demo
    project before the export was marked round-trippable carry one, and it would
    otherwise be read as the header row.
    """
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return [], []
    if rows and rows[0] and isinstance(rows[0][0], str) and \
            "SYNTHETIC DEMO DATA" in rows[0][0]:
        rows = rows[1:]
        if not rows:
            return [], []
    headers = [_norm_header(h) for h in rows[0]]
    data = []
    for r in rows[1:]:
        if all(c is None or (isinstance(c, str) and not c.strip()) for c in r):
            continue
        data.append(list(r))
    return headers, data


def _col(headers: list[str], *aliases: str) -> int:
    """Find a column by any of its alias names; -1 if absent."""
    for alias in aliases:
        key = alias.strip().lower()
        if key in headers:
            return headers.index(key)
    return -1


class ImportRejected(ValueError):
    """Import failed validation. Carries EVERY problem found, not just the first.

    A half-applied AESA configuration is worse than none, so nothing is applied
    until the whole workbook validates.
    """

    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__(f"{len(errors)} validation error(s)")


def _kv_sheet(ws) -> dict[str, object]:
    """Read a two-column Setting/Value sheet into a dict."""
    out: dict[str, object] = {}
    for row in ws.iter_rows(values_only=True):
        if not row or row[0] is None:
            continue
        key = str(row[0]).strip()
        if not key or key.lower() == "setting":
            continue
        out[key] = row[1] if len(row) > 1 else None
    return out


def _parse_aesa_config_workbook(wb: Workbook, default_name: str) -> AESAConfigBundle:
    """Parse a full section-(2) workbook into a validated bundle.

    Collects every error and raises once, so the caller can show the user all
    of them and apply nothing. Validation is delegated to the Pydantic models
    wherever possible — the same models compute reads — so the rules cannot
    drift from the compute path.
    """
    errors: list[dict] = []

    # The preset half reuses the existing parser, which already validates
    # principles / assignments / chain / data against each other.
    preset: SharingPreset | None = None
    try:
        preset = _parse_sharing_workbook(wb, default_name)
    except ValueError as e:
        errors.append({"sheet": "Principles/Chain", "field": "-", "error": str(e)})

    cfg = _kv_sheet(wb["Configuration"]) if "Configuration" in wb.sheetnames else {}

    # boundary_set_id — must name a set the engine actually has
    valid_sets = set(load_boundary_sets())
    boundary_set_id = str(cfg.get("boundary_set_id") or "Sala2020_EF").strip()
    if boundary_set_id not in valid_sets:
        errors.append({
            "sheet": "Configuration", "field": "boundary_set_id",
            "error": f"unknown boundary set '{boundary_set_id}'; "
                     f"valid: {sorted(valid_sets)}",
        })

    sharing_preset_id = str(cfg.get("sharing_preset_id") or "").strip() or None
    if preset is not None:
        name = str(cfg.get("preset_name") or preset.name).strip() or preset.name
        preset = preset.model_copy(update={
            "name": name,
            "description": str(cfg.get("preset_description") or "").strip(),
        })

    # Method Mapping — config-level
    method_mapping: list[MethodPBMapping] = []
    if "Method Mapping" in wb.sheetnames:
        headers, rows = _read_sheet_rows(wb["Method Mapping"])
        i_m = _col(headers, "method tuple", "method")
        i_pb = _col(headers, "pb id")
        i_cf = _col(headers, "conversion factor")
        if i_m < 0 or i_pb < 0:
            errors.append({
                "sheet": "Method Mapping", "field": "-",
                "error": "requires 'Method Tuple' and 'PB ID' columns",
            })
        else:
            for n, r in enumerate(rows, start=2):
                if r[i_m] is None or str(r[i_m]).strip() == "":
                    continue
                tup = [s.strip() for s in str(r[i_m]).split("|") if s.strip()]
                pb = str(r[i_pb] or "").strip()
                if not pb:
                    errors.append({"sheet": "Method Mapping", "field": f"row {n} / PB ID",
                                   "error": "missing PB ID"})
                    continue
                factor = 1.0
                if i_cf >= 0 and r[i_cf] is not None:
                    try:
                        factor = float(r[i_cf])
                    except (TypeError, ValueError):
                        errors.append({
                            "sheet": "Method Mapping",
                            "field": f"row {n} / Conversion Factor",
                            "error": f"not a number: {r[i_cf]!r}",
                        })
                        continue
                try:
                    method_mapping.append(
                        MethodPBMapping(method_tuple=tup, pb_id=pb, conversion_factor=factor))
                except ValidationError as e:
                    errors.append({"sheet": "Method Mapping", "field": f"row {n}",
                                   "error": str(e)})

    # Carbon Budget — config-level
    carbon_budget: CarbonBudgetConfig | None = None
    if "Carbon Budget" in wb.sheetnames:
        ws = wb["Carbon Budget"]
        kv = _kv_sheet(ws)
        if "(none)" not in kv:
            emissions: dict[int, float] = {}
            in_block = False
            for row in ws.iter_rows(values_only=True):
                if not row or row[0] is None:
                    continue
                head = str(row[0]).strip().lower()
                if head == "year":
                    in_block = True
                    continue
                if not in_block:
                    continue
                try:
                    emissions[int(row[0])] = float(row[1])
                except (TypeError, ValueError):
                    errors.append({
                        "sheet": "Carbon Budget", "field": f"year {row[0]!r}",
                        "error": "projected emissions row must be (int year, number)",
                    })
            conv = None
            if str(kv.get("co2e_factor") or "").strip() != "":
                try:
                    conv = {
                        "factor": float(kv["co2e_factor"]),
                        "kind": str(kv.get("co2e_kind") or "ratio").strip(),
                        "source": str(kv.get("co2e_source") or "").strip(),
                    }
                except (TypeError, ValueError):
                    errors.append({
                        "sheet": "Carbon Budget", "field": "co2e_factor",
                        "error": f"not a number: {kv.get('co2e_factor')!r}",
                    })
            payload = {
                "co2e_conversion": conv,
                "initial_budget_gt": kv.get("initial_budget_gt"),
                "budget_source": str(kv.get("budget_source") or "").strip(),
                "start_year": kv.get("start_year"),
                "end_year": kv.get("end_year"),
                "ssp_scenario": str(kv.get("ssp_scenario") or "").strip(),
                "budget_basis": str(kv.get("budget_basis") or "CO2").strip(),
                "provisional": str(kv.get("provisional") or "").strip().upper() == "TRUE",
                "projected_emissions": emissions,
            }
            try:
                # Pydantic is the validator — same model compute uses, so the
                # accepted values cannot drift from what the engine accepts.
                carbon_budget = CarbonBudgetConfig(**payload)
            except ValidationError as e:
                for err in e.errors():
                    errors.append({
                        "sheet": "Carbon Budget",
                        "field": ".".join(str(x) for x in err["loc"]) or "-",
                        "error": err["msg"],
                    })

    if errors:
        raise ImportRejected(errors)

    assert preset is not None  # no errors => preset parsed
    return AESAConfigBundle(
        boundary_set_id=boundary_set_id,
        sharing_preset_id=sharing_preset_id,
        sharing=preset,
        method_mapping=method_mapping,
        carbon_budget=carbon_budget,
    )


def _parse_sharing_workbook(wb: Workbook, default_name: str) -> SharingPreset:
    required = {"Principles", "Category Assignments", "Downscaling Chain", "Sharing Data"}
    missing = required - set(wb.sheetnames)
    if missing:
        raise ValueError(f"xlsx missing required sheet(s): {sorted(missing)}")

    # Principles
    p_headers, p_rows = _read_sheet_rows(wb["Principles"])
    i_id = _col(p_headers, "principle id", "id")
    i_name = _col(p_headers, "name")
    i_desc = _col(p_headers, "description")
    if i_id < 0 or i_name < 0:
        raise ValueError("Principles sheet requires 'Principle ID' and 'Name' columns.")
    principles: list[PrincipleDefinition] = []
    for r in p_rows:
        pid = r[i_id]
        if pid is None or str(pid).strip() == "":
            continue
        principles.append(PrincipleDefinition(
            id=str(pid).strip(),
            name=str(r[i_name] or pid).strip(),
            description=str(r[i_desc] or "").strip() if i_desc >= 0 else "",
        ))
    if not principles:
        raise ValueError("Principles sheet is empty.")
    principle_ids = {p.id for p in principles}

    # Category Assignments
    a_headers, a_rows = _read_sheet_rows(wb["Category Assignments"])
    i_pb = _col(a_headers, "pb id", "impact category")
    i_pri = _col(a_headers, "principle id", "sharing principle", "principle")
    i_just = _col(a_headers, "justification")
    if i_pb < 0 or i_pri < 0:
        raise ValueError("Category Assignments sheet requires 'PB ID' and 'Principle ID' columns.")
    assignments: list[CategoryAssignment] = []
    for r in a_rows:
        pb = r[i_pb]
        pri = r[i_pri]
        if pb is None or pri is None:
            continue
        pri_s = str(pri).strip()
        if pri_s not in principle_ids:
            raise ValueError(
                f"Category '{pb}' references unknown principle '{pri_s}'. "
                f"Add it to the Principles sheet first.",
            )
        assignments.append(CategoryAssignment(
            pb_id=str(pb).strip(),
            principle_id=pri_s,
            justification=str(r[i_just] or "").strip() if i_just >= 0 else "",
        ))

    # Downscaling Chain (definitions)
    c_headers, c_rows = _read_sheet_rows(wb["Downscaling Chain"])
    i_layer = _col(c_headers, "layer")
    i_ln = _col(c_headers, "name")
    i_mode = _col(c_headers, "mode")
    i_fp = _col(c_headers, "fixed principle")
    i_cdesc = _col(c_headers, "description")
    if i_layer < 0 or i_ln < 0 or i_mode < 0:
        raise ValueError("Downscaling Chain sheet requires 'Layer', 'Name', 'Mode' columns.")
    layers_meta: dict[int, dict] = {}
    for r in c_rows:
        if r[i_layer] is None:
            continue
        try:
            num = int(r[i_layer])
        except (TypeError, ValueError) as e:
            raise ValueError(f"Layer column must be integer, got {r[i_layer]!r}") from e
        mode = str(r[i_mode]).strip().lower() if r[i_mode] is not None else ""
        if mode not in ("category_specific", "fixed"):
            raise ValueError(
                f"Layer {num}: mode must be 'category_specific' or 'fixed', got '{mode}'.",
            )
        fp = str(r[i_fp]).strip() if i_fp >= 0 and r[i_fp] else None
        if mode == "fixed":
            if not fp:
                raise ValueError(f"Layer {num}: 'Fixed Principle' required when mode=fixed.")
            if fp not in principle_ids:
                raise ValueError(f"Layer {num}: unknown principle '{fp}'.")
        layers_meta[num] = {
            "name": str(r[i_ln] or f"Layer {num}").strip(),
            "mode": mode,
            "fixed_principle": fp if mode == "fixed" else None,
            "description": str(r[i_cdesc] or "").strip() if i_cdesc >= 0 else "",
            "data": {},
            "resolution": {},
            "sources": {},
        }
    if not layers_meta:
        raise ValueError("Downscaling Chain sheet is empty.")

    # Sharing Data — populate layer data
    d_headers, d_rows = _read_sheet_rows(wb["Sharing Data"])
    i_dl = _col(d_headers, "layer")
    i_dp = _col(d_headers, "principle", "principle id")
    i_sv = _col(d_headers, "system value")
    i_gv = _col(d_headers, "global value")
    i_yr = _col(d_headers, "year")
    # Optional: workbooks exported before the per-principle resolution mode
    # existed have no such column, and must keep importing unchanged.
    i_res = _col(d_headers, "resolution", "resolution mode")
    # Optional for the same reason: workbooks exported while the column was
    # written blank, and workbooks from before it carried anything, must keep
    # importing unchanged.
    i_src = _col(d_headers, "source")
    if min(i_dl, i_dp, i_sv, i_gv, i_yr) < 0:
        raise ValueError(
            "Sharing Data sheet requires Layer, Principle, System Value, Global Value, Year columns.",
        )
    for r in d_rows:
        if r[i_dl] is None or r[i_dp] is None:
            continue
        try:
            num = int(r[i_dl])
            year = int(r[i_yr])
            sys_v = float(r[i_sv])
            glob_v = float(r[i_gv])
        except (TypeError, ValueError) as e:
            raise ValueError(f"Sharing Data row has invalid numeric cell: {r}") from e
        if num not in layers_meta:
            raise ValueError(
                f"Sharing Data references layer {num}, not defined in Downscaling Chain.",
            )
        pid = str(r[i_dp]).strip()
        if pid not in principle_ids:
            raise ValueError(f"Sharing Data row references unknown principle '{pid}'.")
        layers_meta[num]["data"].setdefault(pid, {})[year] = (sys_v, glob_v)

        # Source is per (layer, principle) but repeated per row. Unlike
        # Resolution, a row that disagrees is NOT rejected: provenance is
        # display-only and cannot change a ratio, so the first non-blank value
        # is kept rather than failing an import over a typo in a comment field.
        if i_src >= 0 and r[i_src] is not None and str(r[i_src]).strip():
            layers_meta[num]["sources"].setdefault(pid, str(r[i_src]).strip())

        # Resolution is a property of the (layer, principle) series, but it is
        # carried on every row of that series because the sheet is row-shaped.
        # Blank means step. A row disagreeing with an earlier row for the same
        # principle is rejected rather than silently resolved: the user wrote
        # two different answers to one question, and guessing which they meant
        # would change every ratio that principle produces.
        if i_res >= 0 and r[i_res] is not None and str(r[i_res]).strip():
            mode = str(r[i_res]).strip().lower()
            if mode not in RESOLUTION_MODES:
                raise ValueError(
                    f"Sharing Data row has an unknown Resolution '{r[i_res]}' "
                    f"for principle '{pid}'. Expected one of "
                    f"{', '.join(RESOLUTION_MODES)}, or blank for step.",
                )
            prev = layers_meta[num]["resolution"].get(pid)
            if prev is not None and prev != mode:
                raise ValueError(
                    f"Sharing Data gives principle '{pid}' on layer {num} two "
                    f"different Resolution values ('{prev}' and '{mode}'). "
                    "One principle's series has one resolution mode; make the "
                    "rows agree.",
                )
            layers_meta[num]["resolution"][pid] = mode

    # Build layers in order
    layers: list[DownscalingLayer] = []
    for num in sorted(layers_meta):
        meta = layers_meta[num]
        layers.append(DownscalingLayer(
            layer_number=num,
            name=meta["name"],
            principle_mode=meta["mode"],
            fixed_principle=meta["fixed_principle"],
            description=meta["description"],
            data=meta["data"],
            resolution=meta["resolution"],
            sources=meta["sources"],
        ))

    return SharingPreset(
        id="",  # caller assigns
        name=default_name,
        description="",
        built_in=False,
        principles=principles,
        category_assignments=assignments,
        chain=DownscalingChain(layers=layers),
    )
