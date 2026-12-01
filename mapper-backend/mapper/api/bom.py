# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

"""FastAPI router for the BOM / Archetype module + DSM × LCA pipeline (Phase 2B)."""
from __future__ import annotations

import datetime
import io
import re
import threading
import uuid
from collections.abc import Iterable

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile

from mapper.api.heavy import run_heavy
from mapper.api.project_guard import verify_project_state
from openpyxl import Workbook, load_workbook
from pydantic import BaseModel

from mapper.api.dsm import _current_project, _get_system, _proj_results, _proj_states
from mapper.core import dsm_storage
from mapper.core.bom_engine import (
    add_child_in_roots,
    assign_node_ids,
    assign_ids_to_roots,
    find_node_in_roots,
    find_root_containing,
    flatten_roots,
    flatten_roots_for_year,
    generate_archetype_timeline,
    has_evolution,
    iter_all_materials,
    material_count_total,
    remove_node_in_roots,
    resolve_quantity,
    stage_to_scope,
    summarize_archetype,
    total_mass_kg,
    unlinked_count_total,
    validate_roots,
    validation_error_count,
)
from mapper.core.bom_validator import (
    BOMValidationRow, find_biosphere_link_rows, group_issues, issues_by_node_key, validate_bom,
    BIOSPHERE_LINK_HELP,
)
from mapper.core.bw2_wrapper import PersistentLCARunner, run_archetype_lca, run_lca_multi_method
from mapper.core.dsm_engine import all_cohort_keys
from mapper.core.material_flow_engine import compute_material_flows
from mapper.core.dsm_lca_engine import DSMLCAPipeline
from mapper.models.bom_schemas import (
    CohortMappingEntry,
    Archetype,
    ArchetypeCreate,
    ArchetypeLCARequest,
    ArchetypeLCAResult,
    ArchetypeSummary,
    ArchetypeTimeline,
    BOMNode,
    BOMNodeCreate,
    BOMNodeUpdate,
    CohortMapping,
    CohortMappingResult,
    EcoinventLink,
    FlattenedBOM,
    FlattenedMaterial,
    MaterialEvolution,
    MaterialFlowMultiRequest,
    MaterialFlowRequest,
    MaterialFlowResult,
    MaterialFlowScenarioRun,
    MultiMaterialFlowResult,
    RowUncertainty,
    DSMLCABatchResult,
    DSMLCARequest,
    DSMLCAResult,
    QuantityMilestone,
    ValidationIssue,
    ValidationReport,
)


_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_filename(name: str, fallback: str = "archetype", max_len: int = 100) -> str:
    """Thin alias for the ONE sanitiser -- see :func:`sanitize_filename_part`.

    Kept as a name so existing call sites read unchanged; the BEHAVIOUR is now
    shared. This copy used to replace every unsafe character with ``_``, which
    turned ``Fleet (EU)`` into ``Fleet_EU`` and collided it with ``Fleet EU``.
    """
    return sanitize_filename_part(name, fallback, max_len)


# ── Folder helpers ───────────────────────────────────────────────────────────
# Folders are represented as forward-slash paths. They are implicit from any
# archetype's ``folder`` field plus any empty folders persisted in folders.json.

_FOLDER_SEGMENT = re.compile(r"^[A-Za-z0-9 _-]+$")
MAX_FOLDER_DEPTH = 5


def _normalize_folder(path: str | None) -> str | None:
    """Trim, collapse slashes, validate. Returns None for root, raises on bad input."""
    if path is None:
        return None
    p = path.strip().strip("/")
    if not p:
        return None
    segments = [s for s in p.split("/") if s != ""]
    if len(segments) > MAX_FOLDER_DEPTH:
        raise HTTPException(status_code=400, detail=f"Folder depth exceeds {MAX_FOLDER_DEPTH}")
    for seg in segments:
        if not _FOLDER_SEGMENT.match(seg):
            raise HTTPException(
                status_code=400,
                detail=f"Folder segment '{seg}' contains invalid characters (allowed: letters, digits, space, _, -).",
            )
    return "/".join(segments)


def _all_folder_paths(project: str | None = None) -> list[str]:
    """Union of folders used by archetypes + persisted empty folders."""
    p = project or _current_project()
    folders: set[str] = set(dsm_storage.load_folders(p))
    for arc in _proj_archetypes(p).values():
        if arc.folder:
            folders.add(arc.folder)
            # Include all ancestor paths.
            parts = arc.folder.split("/")
            for i in range(1, len(parts)):
                folders.add("/".join(parts[:i]))
    return sorted(folders)


from mapper.api.cohort_export import excel_response
from mapper.core.run_provenance import (
    provenance_rows as _provenance_rows,
    stamp as _run_stamp,
)
from mapper.core import method_provenance as _mprov_mod


router = APIRouter(tags=["bom"])


# In-memory stores — nested by bw2 project name (outer key). Archetypes persist
# to disk alongside DSM systems; cohort mappings persist with their system;
# DSM×LCA results are transient.
_archetypes: dict[str, dict[str, Archetype]] = {}
_cohort_mappings: dict[str, dict[str, CohortMapping]] = {}
# Per-system batch of results — one DSMLCAResult per method.
_dsm_lca_results: dict[str, dict[str, list[DSMLCAResult]]] = {}
_lock = threading.Lock()


def _now_iso() -> str:
    return datetime.datetime.now().isoformat()


def _proj_archetypes(project: str | None = None) -> dict[str, Archetype]:
    p = project or _current_project()
    return _archetypes.setdefault(p, {})


def _proj_cohort_mappings(project: str | None = None) -> dict[str, CohortMapping]:
    p = project or _current_project()
    return _cohort_mappings.setdefault(p, {})


def _proj_dsm_lca_results(project: str | None = None) -> dict[str, list[DSMLCAResult]]:
    p = project or _current_project()
    return _dsm_lca_results.setdefault(p, {})


def _invalidate_contribution_cache(arc_ids: set[str]) -> None:
    """Drop cached contribution results for these archetypes.

    `_contribution_cache` (mapper/api/lca.py) is keyed by
    ``("archetype", archetype_id, …)`` and is never cleared anywhere. An
    archetype id is STABLE across every edit — the BOM editor, a relink, a
    learning-rate application, and (since ids are preserved by name) an import.
    So without this, a result computed from the previous BOM is served for the
    new one, with nothing on screen saying so.

    Best-effort: cache hygiene must never fail the write it accompanies.
    """
    if not arc_ids:
        return
    try:
        from mapper.api.lca import _contribution_cache

        for key in [
            k
            for k in _contribution_cache
            if isinstance(k, tuple)
            and k
            and isinstance(k[0], tuple)
            and len(k[0]) > 1
            and k[0][0] == "archetype"
            and k[0][1] in arc_ids
        ]:
            _contribution_cache.pop(key, None)
    except Exception:  # pragma: no cover — never fail a write over a cache
        pass


def _persist_archetype(project: str, arc: Archetype) -> None:
    """The ONE place an archetype is written. Saves, then evicts its stale
    contribution results.

    Every mutation route funnels through here so no future one can add a way to
    change a BOM while its cached contribution survives — which is what all nine
    of them did before.
    """
    dsm_storage.save_archetype(project, arc)
    if arc.id:
        _invalidate_contribution_cache({arc.id})


def _includers_message(arcs: list[Archetype]) -> str:
    """'A (folder X), B (root)' for a refusal message, in a stable order."""
    return ", ".join(
        f"'{a.name}' ({'folder ' + a.folder if a.folder else 'root'})"
        for a in sorted(arcs, key=lambda a: ((a.folder or ""), a.name))
    )


def _archetypes_including(
    project: str, arc_id: str, ignore: set[str] | None = None,
) -> list[Archetype]:
    """Archetypes whose ``includes`` reference ``arc_id``, minus ``ignore``."""
    ignore = ignore or set()
    return [
        a for a in _proj_archetypes(project).values()
        if a.id not in ignore and any(i.archetype_id == arc_id for i in (a.includes or []))
    ]


def _forget_archetype(project: str, arc_id: str) -> None:
    """Delete the file AND the cached results. A deleted archetype's entries are
    unreachable rather than wrong, but leaving them is a slow leak and they
    become wrong if the id is ever reused."""
    dsm_storage.delete_archetype_file(project, arc_id)
    _invalidate_contribution_cache({arc_id})


def _assert_includes_resolvable(arc: Archetype, project: str | None = None) -> None:
    """Save-time gate for archetype composition.

    Flatten-time detection is NOT redundant with this: archetype JSON is edited
    on disk, arrives by project import, and round-trips through Excel, none of
    which passes through here. This layer exists because it is the only one
    that can name the cycle helpfully while the user is still looking at it.
    """
    from mapper.core.bom_engine import ArchetypeCompositionError, splice_includes

    if not getattr(arc, "includes", None):
        return
    registry = dict(_proj_archetypes(project) if project else _proj_archetypes())
    # The same child twice would repeat every leaf node_id of that child, and the
    # Monte Carlo draws are keyed by node_id, so the two copies would share one
    # draw. One include with the summed quantity is the same inventory.
    seen: set[str] = set()
    for inc in arc.includes:
        if inc.archetype_id in seen:
            child = registry.get(inc.archetype_id)
            label = f"'{child.name}'" if child is not None else f"id '{inc.archetype_id}'"
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Archetype '{arc.name}' includes {label} more than once. "
                    f"Include it once and set the quantity instead."
                ),
            )
        seen.add(inc.archetype_id)
    if arc.id:
        registry[arc.id] = arc
    try:
        splice_includes(arc, registry)
    except ArchetypeCompositionError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _get_archetype(arc_id: str) -> Archetype:
    arc = _proj_archetypes().get(arc_id)
    if arc is None:
        raise HTTPException(status_code=404, detail=f"Archetype '{arc_id}' not found")
    return arc


# ── Archetype CRUD ───────────────────────────────────────────────────────────


@router.post(
    "/bom/archetypes",
    response_model=Archetype,
    dependencies=[Depends(verify_project_state)],
)
async def create_archetype(body: ArchetypeCreate) -> Archetype:
    folder = _normalize_folder(body.folder)
    arc = Archetype(
        id=str(uuid.uuid4()),
        name=body.name,
        description=body.description,
        category=body.category,
        folder=folder,
        bom=body.bom,
        includes=body.includes,
        created_at=_now_iso(),
        updated_at=_now_iso(),
    )
    assign_ids_to_roots(arc.bom)
    _assert_includes_resolvable(arc)
    project = _current_project()
    with _lock:
        _proj_archetypes(project)[arc.id] = arc  # type: ignore[index]
    _persist_archetype(project, arc)
    return arc


@router.get("/bom/archetypes", response_model=list[ArchetypeSummary])
async def list_archetypes() -> list[ArchetypeSummary]:
    archetypes = _proj_archetypes()
    used_by: dict[str, int] = {}
    for a in archetypes.values():
        for inc in a.includes or []:
            used_by[inc.archetype_id] = used_by.get(inc.archetype_id, 0) + 1
    out: list[ArchetypeSummary] = []
    for arc in archetypes.values():
        row = summarize_archetype(arc)
        dangling = 0
        for inc in arc.includes or []:
            if inc.archetype_id not in archetypes:
                dangling += 1
        row["includes_count"] = len(arc.includes or [])
        row["included_by_count"] = used_by.get(arc.id or "", 0)
        row["dangling_includes"] = dangling
        out.append(ArchetypeSummary(**row))
    return out


# NOTE: specific /bom/archetypes/<literal> routes MUST be declared before the
# parameterized {arc_id} route, otherwise FastAPI resolves the literal as an
# archetype id and returns 404. Forward references are fine — the helpers
# (_build_multi_export_workbook, _sanitize_filename, etc.) are looked up at
# call time, not import time.
@router.get("/bom/archetypes/export-all")
async def export_all_archetypes(folder: str | None = None) -> Response:
    project = _current_project()
    archetypes = list(_proj_archetypes(project).values())
    if folder:
        norm = _normalize_folder(folder)
        archetypes = [
            a for a in archetypes
            if a.folder and (a.folder == norm or a.folder.startswith(f"{norm}/"))
        ]
    if not archetypes:
        raise HTTPException(status_code=404, detail="No archetypes to export in the selected scope.")
    archetypes.sort(key=lambda a: ((a.folder or ""), a.name))
    wb = _build_multi_export_workbook(archetypes)
    tag = _sanitize_filename(folder.replace("/", "_"), "all") if folder else "all"
    filename = f"archetypes_{tag}.xlsx"
    return excel_response(wb, filename, kind="data")


@router.get("/bom/archetypes/{arc_id}/validation-report", response_model=ValidationReport)
async def get_archetype_validation_report(arc_id: str) -> ValidationReport:
    """Return the persisted validation report for ``arc_id``.

    A 404 means the archetype itself is missing. A 200 with ``total_rows == 0``
    and an empty ``issues`` list means the archetype was imported before
    Patch 2 (no validation) or contains no LCA-linked materials yet.
    """
    arc = _get_archetype(arc_id)
    if arc.validation_report is not None:
        return arc.validation_report
    return ValidationReport(
        total_rows=0, valid_rows=0, error_rows=0, warning_rows=0,
        project_name=_current_project(),
    )


@router.get("/bom/archetypes/{arc_id}", response_model=Archetype)
async def get_archetype(arc_id: str) -> Archetype:
    return _get_archetype(arc_id)


@router.put("/bom/archetypes/{arc_id}", response_model=Archetype)
async def update_archetype(arc_id: str, body: ArchetypeCreate) -> Archetype:
    existing = _get_archetype(arc_id)
    folder = _normalize_folder(body.folder)
    # ABSENT is not EMPTY. A client that does not know about composition (an
    # older UI, a script) sends no `includes`, and defaulting that to [] used to
    # wipe the references on every save. Only an explicit list, empty or not,
    # changes them.
    includes = body.includes if "includes" in body.model_fields_set else existing.includes
    updated = Archetype(
        id=arc_id,
        name=body.name,
        description=body.description,
        category=body.category,
        folder=folder,
        bom=body.bom,
        includes=includes,
        created_at=existing.created_at,
        updated_at=_now_iso(),
    )
    assign_ids_to_roots(updated.bom)
    _assert_includes_resolvable(updated)
    project = _current_project()
    with _lock:
        _proj_archetypes(project)[arc_id] = updated
    _persist_archetype(project, updated)
    return updated


@router.delete("/bom/archetypes/{arc_id}")
async def delete_archetype(arc_id: str) -> dict[str, bool]:
    project = _current_project()
    archetypes = _proj_archetypes(project)
    if arc_id not in archetypes:
        raise HTTPException(status_code=404, detail="Archetype not found")
    users = _archetypes_including(project, arc_id)
    if users:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot delete '{archetypes[arc_id].name}': it is included by "
                f"{_includers_message(users)}. Remove those references first."
            ),
        )
    with _lock:
        archetypes.pop(arc_id, None)
        # Clean any cohort mappings (in this project) that pointed at this archetype.
        mappings = _proj_cohort_mappings(project)
        for sys_id, mapping in list(mappings.items()):
            mapping.mappings = [m for m in mapping.mappings if m.archetype_id != arc_id]
            mappings[sys_id] = mapping
            dsm_storage.save_cohort_mappings(project, sys_id, mapping)
    _forget_archetype(project, arc_id)
    return {"deleted": True}


# ── Folder endpoints ─────────────────────────────────────────────────────────


class MoveArchetypeBody(BaseModel):
    archetype_id: str
    new_folder: str | None = None


class FolderCreateBody(BaseModel):
    path: str


class FolderRenameBody(BaseModel):
    old_path: str
    new_path: str


class FolderDeleteBody(BaseModel):
    path: str
    delete_archetypes: bool = False


@router.get("/bom/folders")
async def list_folders() -> list[str]:
    return _all_folder_paths()


@router.post("/bom/folders/create")
async def create_folder(body: FolderCreateBody) -> dict:
    norm = _normalize_folder(body.path)
    if norm is None:
        raise HTTPException(status_code=400, detail="Root folder cannot be explicitly created.")
    project = _current_project()
    folders = set(dsm_storage.load_folders(project))
    folders.add(norm)
    # Include all ancestors so the tree visibly expands.
    parts = norm.split("/")
    for i in range(1, len(parts)):
        folders.add("/".join(parts[:i]))
    dsm_storage.save_folders(project, sorted(folders))
    return {"path": norm, "folders": _all_folder_paths(project)}


@router.post("/bom/folders/rename")
async def rename_folder(body: FolderRenameBody) -> dict:
    old = _normalize_folder(body.old_path)
    new = _normalize_folder(body.new_path)
    if old is None or new is None:
        raise HTTPException(status_code=400, detail="Cannot rename the root folder.")
    if old == new:
        return {"renamed": 0, "folders": _all_folder_paths()}
    project = _current_project()
    archetypes = _proj_archetypes(project)
    renamed = 0
    with _lock:
        for arc in archetypes.values():
            if not arc.folder:
                continue
            if arc.folder == old or arc.folder.startswith(old + "/"):
                arc.folder = new + arc.folder[len(old):]
                arc.updated_at = _now_iso()
                _persist_archetype(project, arc)
                renamed += 1
        # Update persisted empty-folder list.
        folders = set(dsm_storage.load_folders(project))
        remapped: set[str] = set()
        for f in folders:
            if f == old or f.startswith(old + "/"):
                remapped.add(new + f[len(old):])
            else:
                remapped.add(f)
        dsm_storage.save_folders(project, sorted(remapped))
    return {"renamed": renamed, "folders": _all_folder_paths(project)}


@router.post("/bom/folders/delete")
async def delete_folder(body: FolderDeleteBody) -> dict:
    path = _normalize_folder(body.path)
    if path is None:
        raise HTTPException(status_code=400, detail="Cannot delete the root folder.")
    project = _current_project()
    archetypes = _proj_archetypes(project)
    affected = [arc for arc in archetypes.values()
                if arc.folder == path or (arc.folder and arc.folder.startswith(path + "/"))]
    deleted_arcs = 0
    moved_arcs = 0
    if body.delete_archetypes:
        # An archetype may go with its folder only if nothing that stays
        # includes it. Archetypes deleted in the same call may include each other.
        going = {a.id for a in affected if a.id}
        blocked: list[str] = []
        for a in affected:
            if not a.id:
                continue
            users = _archetypes_including(project, a.id, ignore=going)
            if users:
                blocked.append(f"'{a.name}' is included by {_includers_message(users)}")
        if blocked:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot delete folder '{path}': "
                    + "; ".join(blocked)
                    + ". Remove those references first."
                ),
            )
    with _lock:
        if body.delete_archetypes:
            # Remove those archetypes entirely.
            mappings = _proj_cohort_mappings(project)
            for arc in affected:
                if arc.id:
                    archetypes.pop(arc.id, None)
                    _forget_archetype(project, arc.id)
                    for sys_id, mapping in list(mappings.items()):
                        before = len(mapping.mappings)
                        mapping.mappings = [m for m in mapping.mappings if m.archetype_id != arc.id]
                        if len(mapping.mappings) != before:
                            dsm_storage.save_cohort_mappings(project, sys_id, mapping)
                    deleted_arcs += 1
        else:
            # Move to root.
            for arc in affected:
                arc.folder = None
                arc.updated_at = _now_iso()
                _persist_archetype(project, arc)
                moved_arcs += 1
        # Remove the folder and any descendants from the persisted list.
        folders = set(dsm_storage.load_folders(project))
        folders = {f for f in folders if not (f == path or f.startswith(path + "/"))}
        dsm_storage.save_folders(project, sorted(folders))
    return {"deleted_archetypes": deleted_arcs, "moved_archetypes": moved_arcs, "folders": _all_folder_paths(project)}


@router.post("/bom/archetypes/move", response_model=Archetype)
async def move_archetype(body: MoveArchetypeBody) -> Archetype:
    arc = _get_archetype(body.archetype_id)
    new_folder = _normalize_folder(body.new_folder)
    arc.folder = new_folder
    arc.updated_at = _now_iso()
    project = _current_project()
    _persist_archetype(project, arc)
    return arc


# ── BOM tree node operations ─────────────────────────────────────────────────


@router.post("/bom/archetypes/{arc_id}/nodes", response_model=Archetype)
async def add_bom_node(arc_id: str, body: BOMNodeCreate) -> Archetype:
    arc = _get_archetype(arc_id)
    assign_node_ids(body.node)
    ok = add_child_in_roots(arc.bom, body.parent_node_id, body.node)
    if not ok:
        raise HTTPException(
            status_code=404,
            detail=f"Parent node '{body.parent_node_id}' not found in this archetype",
        )
    # A new linked row is validated like an edited one, so its warning reaches the banner too.
    for added in list(iter_all_materials([body.node])):
        _revalidate_node(arc, added)
    arc.updated_at = _now_iso()
    _persist_archetype(_current_project(), arc)
    return arc


@router.put("/bom/archetypes/{arc_id}/nodes/{node_id}", response_model=BOMNode)
async def update_bom_node(arc_id: str, node_id: str, body: BOMNodeUpdate) -> BOMNode:
    arc = _get_archetype(arc_id)
    node = find_node_in_roots(arc.bom, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    old_name = node.name
    if body.name is not None:
        node.name = body.name
    if body.quantity is not None:
        node.quantity = body.quantity
    if body.unit is not None:
        node.unit = body.unit
    if "scope" in body.model_fields_set:
        if body.scope is None:
            node.scope = None
        elif body.scope in ("inflows", "stock", "outflows"):
            node.scope = body.scope
            # Auto-derive is_annual from scope unless the same request also
            # sets is_annual explicitly (caller override wins).
            if body.is_annual is None:
                node.is_annual = body.scope == "stock"
        else:
            raise HTTPException(status_code=400, detail=f"Invalid scope: {body.scope!r}")
    if body.is_annual is not None:
        node.is_annual = body.is_annual
    # Declare the basis in-app, per stage, with no re-import. Re-importing an
    # archetype is what orphaned the WP5 cohort mapping on 2026-08-04, so the
    # migration route for the project that most needs a basis must not be the
    # one that breaks it. "unset" clears back to undeclared (multiplier 1).
    if body.basis is not None:
        node.basis = None if body.basis == "unset" else body.basis
    # Per-row pedigree. The expression rule is enforced here as well as at
    # import and at compute: an expression row inherits its uncertainty from
    # the parameters it references, and carrying its own too would draw the
    # shared driver twice. Rejecting at the edit boundary means the user finds
    # out when they set it, not when they press Run.
    if body.uncertainty is not None:
        if body.uncertainty == "unset":
            node.uncertainty = None
        elif node.quantity_expression:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"'{node.name}' has a parameter expression, so its uncertainty comes "
                    "from the parameters in that expression. Score those instead — "
                    "carrying its own as well would draw the shared driver twice and "
                    "narrow the reported spread."
                ),
            )
        else:
            node.uncertainty = body.uncertainty
    # Provenance for the row. Nothing computes from it; it is here so a
    # modelling assumption travels with the row it justifies.
    if body.description is not None:
        node.description = None if body.description == "unset" else body.description
    # Fleet time basis. "unset" returns the node to inheriting (nearest
    # ancestor, else the stage default).
    if body.time_basis is not None:
        node.time_basis = None if body.time_basis == "unset" else body.time_basis
    if body.ecoinvent_activity is not None:
        node.ecoinvent_activity = body.ecoinvent_activity
        # Linking an activity makes a node a material.
        if node.children:
            raise HTTPException(
                status_code=400,
                detail="Cannot link an ecoinvent activity to a component with children.",
            )
        node.node_type = "material"
    # Distinguish "field omitted" (leave evolution alone) from "explicitly null"
    # (clear evolution back to fixed). Both `null` and `{"method": "fixed"}`
    # clear the field so the caller can reset a learning_rate/milestones entry.
    if "evolution" in body.model_fields_set:
        if body.evolution is None or body.evolution.method == "fixed":
            node.evolution = None
        else:
            if node.node_type != "material":
                raise HTTPException(
                    status_code=400,
                    detail="Only material leaves can carry an evolution.",
                )
            node.evolution = body.evolution
    # Everything the row validator reads: the amount (literal or expression), the unit, the BOM
    # name (name_mismatch) and the link itself.
    if any(v is not None for v in (body.quantity, body.quantity_expression, body.unit, body.name,
                                    body.ecoinvent_activity)):
        _revalidate_node(arc, node, old_name=old_name)
    arc.updated_at = _now_iso()
    _persist_archetype(_current_project(), arc)
    return node


def _stage_of(arc: Archetype, node: BOMNode) -> str:
    return next((r.name for r in arc.bom if find_node_in_roots([r], node.id or "") is not None), "")


def _is_linked(node: BOMNode) -> bool:
    link = node.ecoinvent_activity
    return bool(link and ((link.database or "").strip() or (link.code or "").strip()))


def _sync_validation_report(
    arc: Archetype, replace: dict[tuple[str, str], list[ValidationIssue]],
) -> None:
    """Keep the STORED report (the banner, "View report" and the counts) in step with an edit.

    ``replace`` maps an edited row, ``(stage, name)``, to its fresh findings; those rows' old
    findings are dropped first. Findings of rows that no longer exist are dropped too (a deleted
    row). Every other finding, with the sheet row it came from, is left as the import wrote it,
    so only the edited rows are re-validated. The per-stage ``stage_scope_defaulted`` advisory
    belongs to the stage and is never touched here. Grouping uses the validator's own rule.
    """
    base = arc.validation_report
    live = {(root.name, m.name) for root in arc.bom for m in iter_all_materials([root])}
    stages = {root.name for root in arc.bom}
    kept = [
        i for i in (base.issues if base else [])
        if (i.error_type == "stage_scope_defaulted" and i.stage in stages)
        or (i.error_type != "stage_scope_defaulted" and (i.stage, i.name) in live
            and (i.stage, i.name) not in replace)
    ]
    issues = kept + [i for fresh in replace.values() for i in fresh]
    if base is None and not issues:
        return
    rows = [i for i in issues if i.error_type != "stage_scope_defaulted"]
    err = {(i.stage, i.name) for i in rows if i.severity == "error"}
    warn = {(i.stage, i.name) for i in rows if i.severity == "warning"} - err
    # An archetype that was never validated knows only the rows seen so far; one that was
    # imported counts every linked row, all of which the import (or an add) has checked.
    total = (sum(1 for root in arc.bom for m in iter_all_materials([root]) if _is_linked(m))
             if base is not None else len(err) + len(warn))
    arc.validation_report = ValidationReport(
        total_rows=total,
        valid_rows=max(0, total - len(err) - len(warn)) if base is not None else 0,
        error_rows=len(err),
        warning_rows=len(warn),
        issues=issues,
        groups=group_issues(issues),
        project_name=(base.project_name if base else None) or _current_project(),
        bw2_lookups=base.bw2_lookups if base else 0,
        cache_hits=base.cache_hits if base else 0,
    )


def _revalidate_node(arc: Archetype, node: BOMNode, old_name: str | None = None) -> None:
    """Re-run the row validator on ONE edited material, so the editor's row status AND the stored
    report (banner, "View report", counts) follow the edit (fixing a quantity's sign must clear
    its waste warning; relinking must replace the old link's messages). The upload validator
    stays the only full pass.

    Skipped when the link cannot be checked here (database not in this project): the stored
    status and report are then left exactly as they were rather than flipped to an error by an
    environment problem. The per-stage ``stage_scope_defaulted`` warning belongs to the stage,
    not the row, and is not recomputed.
    """
    link = node.ecoinvent_activity
    if node.node_type != "material" or link is None:
        return
    stage = _stage_of(arc, node)
    old_key = (stage, old_name if old_name is not None else node.name)
    # Keep the sheet row the finding came from (it is in the stored report); a row with no
    # finding yet has none, and a synthetic 0 is what the validator documents for that.
    prior = next((i.row_idx for i in (arc.validation_report.issues if arc.validation_report else [])
                  if (i.stage, i.name) == old_key and i.error_type != "stage_scope_defaulted"), 0)
    row = BOMValidationRow(
        archetype=arc.name, stage=stage, row_idx=prior, name=node.name,
        database=link.database, code=link.code,
        ecoinvent_name=link.name or "", ecoinvent_location=link.location or "",
        unit=node.unit or "",
        quantity=node.quantity, quantity_is_expression=bool(node.quantity_expression),
    )
    try:
        report = validate_bom([row], project_name=_current_project())
    except Exception:  # pragma: no cover - never fail an edit over a status refresh
        return
    issues = [i for i in report.issues if i.error_type != "stage_scope_defaulted"]
    if any(i.error_type == "database_missing" for i in issues):
        return
    node.validation_status = "error" if any(i.severity == "error" for i in issues) else ("warning" if issues else "ok")
    node.validation_message = "; ".join(i.message for i in issues) or None
    # A rename moves the findings to the new name: drop the old key's, store the new key's.
    if old_key != (stage, node.name):
        _sync_validation_report(arc, {old_key: []})
    _sync_validation_report(arc, {(stage, node.name): issues})


@router.delete("/bom/archetypes/{arc_id}/nodes/{node_id}", response_model=Archetype)
async def delete_bom_node(arc_id: str, node_id: str) -> Archetype:
    arc = _get_archetype(arc_id)
    ok = remove_node_in_roots(arc.bom, node_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    _sync_validation_report(arc, {})          # the deleted rows' findings go with them
    arc.updated_at = _now_iso()
    _persist_archetype(_current_project(), arc)
    return arc


# ── BOM analysis ─────────────────────────────────────────────────────────────


@router.get("/bom/archetypes/{arc_id}/flatten", response_model=FlattenedBOM)
async def flatten_archetype(
    arc_id: str, year: int | None = None, scenario: str | None = None
) -> FlattenedBOM:
    # Resolve first: a BOM row holding an expression carries quantity = 1.0 as
    # a placeholder, so an unresolved flatten reports 1 kg of petrol and a
    # total_mass_kg to match. `year` is honoured as the keyframe resolution
    # year, which is what it already meant to the year-aware flattener.
    from mapper.api.lca import _load_and_splice_archetype, _resolve_archetype_parameters

    arc = _resolve_archetype_parameters(
        _load_and_splice_archetype(arc_id), scenario, year if year is not None else 2025
    )
    materials = (
        flatten_roots_for_year(arc.bom, year) if year is not None else flatten_roots(arc.bom)
    )
    return FlattenedBOM(
        archetype_id=arc_id,
        materials=materials,
        total_mass_kg=total_mass_kg(materials),
        unlinked_count=sum(1 for m in materials if m.ecoinvent_activity is None),
    )


# ── Timeline endpoints ───────────────────────────────────────────────────────


def _expand_years(
    years_csv: str | None, year_start: int | None, year_end: int | None, step: int
) -> list[int]:
    if years_csv:
        out: list[int] = []
        for tok in years_csv.split(","):
            tok = tok.strip()
            if not tok:
                continue
            try:
                out.append(int(tok))
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid year '{tok}' in years=")
        if not out:
            raise HTTPException(status_code=400, detail="years= was empty.")
        return sorted(set(out))
    if year_start is None or year_end is None:
        raise HTTPException(
            status_code=400,
            detail="Provide either years=a,b,c or both year_start and year_end.",
        )
    if year_start > year_end:
        raise HTTPException(status_code=400, detail="year_start must be ≤ year_end.")
    if step <= 0:
        raise HTTPException(status_code=400, detail="step must be positive.")
    return list(range(year_start, year_end + 1, step))


@router.get("/bom/archetypes/{arc_id}/timeline", response_model=ArchetypeTimeline)
async def get_archetype_timeline(
    arc_id: str,
    years: str | None = None,
    year_start: int | None = None,
    year_end: int | None = None,
    step: int = 5,
) -> ArchetypeTimeline:
    arc = _get_archetype(arc_id)
    year_list = _expand_years(years, year_start, year_end, step)
    return generate_archetype_timeline(arc, year_list)


class TimelineCompareRow(BaseModel):
    node_id: str
    name: str
    path: list[str]
    unit: str
    year_start: int
    year_end: int
    quantity_start: float
    quantity_end: float
    delta: float
    delta_pct: float | None  # None when quantity_start == 0
    has_evolution: bool


class TimelineCompareResult(BaseModel):
    archetype_id: str
    year_start: int
    year_end: int
    rows: list[TimelineCompareRow]
    total_mass_start: float
    total_mass_end: float


@router.get(
    "/bom/archetypes/{arc_id}/timeline/compare", response_model=TimelineCompareResult
)
async def compare_archetype_timeline(
    arc_id: str, year_start: int, year_end: int
) -> TimelineCompareResult:
    arc = _get_archetype(arc_id)
    if year_start > year_end:
        raise HTTPException(status_code=400, detail="year_start must be ≤ year_end.")
    timeline = generate_archetype_timeline(arc, [year_start, year_end])
    rows: list[TimelineCompareRow] = []
    for r in timeline.rows:
        q0 = r.quantities.get(year_start, 0.0)
        q1 = r.quantities.get(year_end, 0.0)
        delta = q1 - q0
        delta_pct = (delta / q0 * 100.0) if q0 else None
        rows.append(
            TimelineCompareRow(
                node_id=r.node_id,
                name=r.name,
                path=r.path,
                unit=r.unit,
                year_start=year_start,
                year_end=year_end,
                quantity_start=q0,
                quantity_end=q1,
                delta=delta,
                delta_pct=delta_pct,
                has_evolution=r.has_evolution,
            )
        )
    return TimelineCompareResult(
        archetype_id=arc_id,
        year_start=year_start,
        year_end=year_end,
        rows=rows,
        total_mass_start=timeline.total_mass_by_year.get(year_start, 0.0),
        total_mass_end=timeline.total_mass_by_year.get(year_end, 0.0),
    )


class ApplyLearningRateRequest(BaseModel):
    node_ids: list[str] | None = None  # None → all materials
    learning_rate: float | None = None  # None → reset evolution to fixed
    base_year: int = 2025
    reset: bool = False  # Explicit reset flag; also triggered by learning_rate=None.


@router.post("/bom/archetypes/{arc_id}/apply-learning-rate", response_model=Archetype)
async def apply_learning_rate(
    arc_id: str, body: ApplyLearningRateRequest
) -> Archetype:
    arc = _get_archetype(arc_id)
    target: set[str] | None = set(body.node_ids) if body.node_ids else None
    reset = body.reset or body.learning_rate is None
    touched = 0
    for m in iter_all_materials(arc.bom):
        if target is not None and (m.id or "") not in target:
            continue
        if reset:
            m.evolution = None
        else:
            m.evolution = MaterialEvolution(
                method="learning_rate",
                learning_rate=body.learning_rate,
                base_year=body.base_year,
            )
        touched += 1
    if touched == 0:
        raise HTTPException(status_code=400, detail="No materials matched the given node_ids.")
    arc.updated_at = _now_iso()
    _persist_archetype(_current_project(), arc)
    return arc


class ApplyReboundEffectRequest(BaseModel):
    node_ids: list[str] | None = None  # None → all materials
    rebound_rate: float | None = None  # None → reset evolution to fixed
    base_year: int = 2025
    applies_to_stages: list[str] | None = None
    reset: bool = False


@router.post("/bom/archetypes/{arc_id}/apply-rebound-effect", response_model=Archetype)
async def apply_rebound_effect(
    arc_id: str, body: ApplyReboundEffectRequest
) -> Archetype:
    arc = _get_archetype(arc_id)
    target: set[str] | None = set(body.node_ids) if body.node_ids else None
    reset = body.reset or body.rebound_rate is None
    touched = 0
    for m in iter_all_materials(arc.bom):
        if target is not None and (m.id or "") not in target:
            continue
        if reset:
            m.evolution = None
        else:
            m.evolution = MaterialEvolution(
                method="rebound_effect",
                rebound_rate=body.rebound_rate,
                base_year=body.base_year,
                applies_to_stages=body.applies_to_stages,
            )
        touched += 1
    if touched == 0:
        raise HTTPException(status_code=400, detail="No materials matched the given node_ids.")
    arc.updated_at = _now_iso()
    _persist_archetype(_current_project(), arc)
    return arc


class ApplyMilestonesRequest(BaseModel):
    node_id: str
    milestones: list[QuantityMilestone]


@router.post("/bom/archetypes/{arc_id}/apply-milestones", response_model=BOMNode)
async def apply_milestones(arc_id: str, body: ApplyMilestonesRequest) -> BOMNode:
    arc = _get_archetype(arc_id)
    node = find_node_in_roots(arc.bom, body.node_id)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{body.node_id}' not found")
    if node.node_type != "material":
        raise HTTPException(status_code=400, detail="Milestones only apply to material leaves.")
    if len(body.milestones) < 2:
        raise HTTPException(status_code=400, detail="Provide at least two milestones.")
    node.evolution = MaterialEvolution(
        method="milestones",
        milestones=sorted(body.milestones, key=lambda m: m.year),
    )
    arc.updated_at = _now_iso()
    _persist_archetype(_current_project(), arc)
    return node


@router.post("/bom/archetypes/{arc_id}/lca", response_model=ArchetypeLCAResult)
async def standalone_lca(arc_id: str, body: ArchetypeLCARequest) -> ArchetypeLCAResult:
    return await run_heavy(_standalone_lca_sync, arc_id=arc_id, body=body)


def _standalone_lca_sync(arc_id: str, body: ArchetypeLCARequest) -> ArchetypeLCAResult:
    # Same preparation as every other demand builder. This route has no
    # frontend caller, which is exactly why it went unnoticed: nothing
    # hand-tested it, so it computed every expression row at its 1.0
    # placeholder.
    from mapper.api.lca import _load_and_splice_archetype, _resolve_archetype_parameters
    from mapper.api.parameters import validate_parameter_scenarios

    validate_parameter_scenarios(body.parameter_scenario)
    arc = _resolve_archetype_parameters(
        _load_and_splice_archetype(arc_id), body.parameter_scenario
    )
    err_count = validation_error_count(arc.bom)
    if err_count:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "validation_failed",
                "message": (
                    f"Archetype '{arc.name}' has {err_count} row(s) with unresolved "
                    "ecoinvent links. LCA computation is blocked until they are fixed."
                ),
                "archetype_id": arc.id,
                "archetype_name": arc.name,
                "error_rows": err_count,
                "report_url": f"/api/bom/archetypes/{arc.id}/validation-report",
            },
        )
    issues = validate_roots(arc.bom)
    unlinked = [i for i in issues if "no ecoinvent activity" in i]
    if unlinked:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot run LCA: {len(unlinked)} unlinked material(s). First issue: {unlinked[0]}",
        )
    materials: list[FlattenedMaterial] = flatten_roots(arc.bom)
    # demand keyed by (db, code) → amount × external multiplier
    demand: dict[tuple[str, str], float] = {}
    for m in materials:
        if m.ecoinvent_activity is None:
            continue
        key = (m.ecoinvent_activity.database, m.ecoinvent_activity.code)
        demand[key] = demand.get(key, 0.0) + m.quantity * body.amount

    try:
        result = run_archetype_lca(demand, tuple(body.method))
    except Exception as e:  # pragma: no cover — bw2 errors bubble up
        raise HTTPException(status_code=500, detail=f"LCA failed: {e}")

    # Map per-activity scores back to per-material names.
    impact_by_material: dict[str, float] = {}
    by_activity = result["by_activity"]
    for m in materials:
        if m.ecoinvent_activity is None:
            continue
        key = (m.ecoinvent_activity.database, m.ecoinvent_activity.code)
        score = by_activity.get(key, 0.0)
        # Multiple materials can share an activity — split proportionally to qty.
        same_act_qty = sum(
            x.quantity for x in materials
            if x.ecoinvent_activity is not None
            and (x.ecoinvent_activity.database, x.ecoinvent_activity.code) == key
        )
        share = (m.quantity / same_act_qty) if same_act_qty > 0 else 0.0
        impact_by_material[m.name] = impact_by_material.get(m.name, 0.0) + score * share

    return ArchetypeLCAResult(
        archetype_id=arc_id,
        method=body.method,
        score=result["score"],
        unit=result["unit"],
        amount=body.amount,
        impact_by_material=impact_by_material,
    )


# ── Cohort mapping ───────────────────────────────────────────────────────────


@router.post(
    "/dsm/systems/{system_id}/cohort-mappings", response_model=CohortMappingResult
)
async def set_cohort_mappings(system_id: str, body: CohortMapping) -> CohortMappingResult:
    sys_def = _get_system(system_id)
    project = _current_project()
    archetypes = _proj_archetypes(project)
    valid_cohorts = set(all_cohort_keys(sys_def.dimensions))

    invalid_cohorts: list[str] = []
    invalid_archetypes: list[str] = []
    seen_cohorts: set[str] = set()
    cleaned: list = []

    for entry in body.mappings:
        if entry.cohort_key not in valid_cohorts:
            invalid_cohorts.append(entry.cohort_key)
            continue
        if entry.archetype_id not in archetypes:
            invalid_archetypes.append(entry.archetype_id)
            continue
        if entry.cohort_key in seen_cohorts:
            continue
        # Clamp scaling factor to a sane positive value.
        if entry.scaling_factor <= 0:
            entry.scaling_factor = 1.0
        seen_cohorts.add(entry.cohort_key)
        cleaned.append(entry)

    body.mappings = cleaned
    body.mfa_system_id = system_id
    _proj_cohort_mappings(project)[system_id] = body
    dsm_storage.save_cohort_mappings(project, system_id, body)

    return CohortMappingResult(
        mapped_cohorts=len(cleaned),
        unmapped_cohorts=sorted(valid_cohorts - seen_cohorts),
        invalid_cohorts=invalid_cohorts,
        invalid_archetypes=invalid_archetypes,
    )


@router.get(
    "/dsm/systems/{system_id}/cohort-mappings", response_model=CohortMapping
)
async def get_cohort_mappings(system_id: str) -> CohortMapping:
    _get_system(system_id)
    return _proj_cohort_mappings().get(
        system_id, CohortMapping(mfa_system_id=system_id, mappings=[])
    )


_COHORT_MAPPING_COLUMNS = ["fuel_type", "size", "archetype", "scaling_factor"]


def _cohort_template_workbook(
    sys_def,
    existing: CohortMapping | None = None,
    archetypes_by_id: dict[str, str] | None = None,
) -> Workbook:
    """Build a cohort-mappings xlsx template listing every valid cohort combination
    for the system. When ``existing`` is provided, pre-fills the archetype +
    scaling_factor + color cells from current mappings — supports round-trip
    export.

    Column order: nad dimensions, archetype, scaling_factor, color (Patch 4AK).
    The Color column stores per-row color overrides as ``#RRGGBB`` hex; empty
    cells mean "no override → algorithm default."
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Mappings"
    from openpyxl.styles import Alignment, Font, PatternFill

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="374151")
    nads = [d for d in sys_def.dimensions if not d.is_age]
    nad_names = [d.name for d in nads]
    # Patch 4AK — Color column appended at the end.
    headers = nad_names + ["archetype", "scaling_factor", "color"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "A2"

    # Build lookups from `existing` for round-trip fill.
    entries_by_ck: dict[str, CohortMappingEntry] = {}
    row_colors: dict[str, str] = {}
    if existing is not None:
        for entry in existing.mappings:
            entries_by_ck[entry.cohort_key] = entry
        row_colors = dict(existing.row_colors or {})
    archetypes_by_id = archetypes_by_id or {}

    for ck in all_cohort_keys(sys_def.dimensions):
        parts = ck.split("|") if ck else []
        entry = entries_by_ck.get(ck)
        arc_name = ""
        sf_val: str | float = ""
        if entry is not None:
            arc_name = archetypes_by_id.get(entry.archetype_id, entry.archetype_id)
            sf_val = entry.scaling_factor
        color = row_colors.get(ck, "")
        row = list(parts) + [arc_name, sf_val, color]
        ws.append(row)

    for col_letter, width in zip(
        "ABCDEFGHIJK",
        [16, 16, 16, 16, 28, 14, 12],
    ):
        ws.column_dimensions[col_letter].width = width
    return wb


@router.get("/dsm/systems/{system_id}/cohort-mappings/template")
async def get_cohort_mappings_template(system_id: str) -> Response:
    sys_def = _get_system(system_id)
    # Patch 4AK — round-trip export: include current mappings + row colors
    # if any. Existing single-system callers (the LCA Architect "blank
    # template" path) still work because the file structure is identical;
    # the cells are just filled in.
    project = _current_project()
    existing = _proj_cohort_mappings(project).get(system_id)
    archetypes = _proj_archetypes(project)
    archetypes_by_id = {arc_id: arc.name for arc_id, arc in archetypes.items()}
    wb = _cohort_template_workbook(sys_def, existing, archetypes_by_id)
    filename = build_template_filename(sys_def.name, "cohort_mappings", fallback="system")
    return excel_response(wb, filename, kind="data")


def _parse_cohort_upload(data: bytes, filename: str, nad_names: list[str]) -> list[dict]:
    """Parse xlsx or csv file into a list of {dim1: ..., dim2: ..., archetype, scaling_factor} dicts.

    Accepts any column order; requires archetype + scaling_factor + at least one
    dimension column (matched case-insensitively against non-age dimension names).
    """
    lower = filename.lower()
    rows: list[list] = []
    if lower.endswith((".xlsx", ".xlsm")):
        wb = load_workbook(io.BytesIO(data), data_only=True)
        ws = wb.active
        for r in ws.iter_rows(values_only=True):
            rows.append(list(r))
    else:
        import csv as _csv
        text = data.decode("utf-8-sig", errors="replace").splitlines()
        for r in _csv.reader(text):
            rows.append(list(r))

    if not rows:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    header = [str(c or "").strip().lower() for c in rows[0]]
    if "archetype" not in header:
        raise HTTPException(status_code=400, detail="Missing required column 'archetype'.")
    if "scaling_factor" not in header:
        raise HTTPException(status_code=400, detail="Missing required column 'scaling_factor'.")

    # Map each non-age dimension name → column index (case-insensitive).
    lower_nads = {n.lower(): n for n in nad_names}
    dim_cols: dict[str, int] = {}
    for idx, h in enumerate(header):
        if h in lower_nads:
            dim_cols[lower_nads[h]] = idx
    if len(dim_cols) == 0:
        raise HTTPException(
            status_code=400,
            detail=f"No dimension columns recognized. Expected one of: {', '.join(nad_names)}.",
        )
    arc_idx = header.index("archetype")
    scale_idx = header.index("scaling_factor")
    # Patch 4AK — optional Color column. Absent in pre-4AK templates,
    # which still parse cleanly (color defaults to '').
    color_idx = header.index("color") if "color" in header else -1

    out: list[dict] = []
    for raw in rows[1:]:
        if not raw or all((c is None or str(c).strip() == "") for c in raw):
            continue
        # Pad row if shorter than header.
        while len(raw) < len(header):
            raw.append(None)
        entry: dict = {}
        for name, idx in dim_cols.items():
            val = raw[idx]
            entry[name] = str(val).strip() if val is not None else ""
        arc = raw[arc_idx]
        entry["archetype"] = str(arc).strip() if arc is not None else ""
        sf = raw[scale_idx]
        try:
            entry["scaling_factor"] = float(sf) if sf not in (None, "") else 1.0
        except (TypeError, ValueError):
            entry["scaling_factor"] = 1.0
        if color_idx >= 0:
            cval = raw[color_idx]
            entry["color"] = str(cval).strip() if cval is not None else ""
        else:
            entry["color"] = ""
        out.append(entry)
    return out


# Patch 4AK — strict #RRGGBB hex matcher for the Color column.
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _normalize_color(raw: str) -> tuple[str | None, bool]:
    """Returns (hex_or_None, is_error). Empty / 'auto' → (None, False).
    Valid hex → (normalized lowercase hex, False). Otherwise → (None, True).
    """
    s = (raw or "").strip()
    if s == "" or s.lower() == "auto":
        return None, False
    if _HEX_RE.match(s):
        return s.lower(), False
    return None, True


@router.post(
    "/dsm/systems/{system_id}/cohort-mappings/upload",
    response_model=CohortMappingResult,
)
async def upload_cohort_mappings(
    system_id: str, file: UploadFile = File(...)
) -> CohortMappingResult:
    """Upload cohort mappings from xlsx/csv. Dimension columns (e.g. fuel_type,
    size) plus ``archetype`` and ``scaling_factor`` are required. Empty archetype
    cells mark the cohort as unmapped. Replaces all existing mappings.
    """
    sys_def = _get_system(system_id)
    project = _current_project()
    archetypes = _proj_archetypes(project)
    nads = [d for d in sys_def.dimensions if not d.is_age]
    nad_names = [d.name for d in nads]

    data = await file.read()
    parsed = _parse_cohort_upload(data, file.filename or "upload.xlsx", nad_names)

    # Build name→id map for archetype lookup (case-insensitive).
    name_to_id: dict[str, str] = {}
    for arc_id, arc in archetypes.items():
        name_to_id[arc.name.lower()] = arc_id

    entries = []
    invalid_cohorts: list[str] = []
    invalid_archetypes: list[str] = []
    # Patch 4AK — Color column tracking.
    row_colors: dict[str, str] = {}
    invalid_row_colors: list[str] = []
    seen: set[str] = set()
    valid_keys = set(all_cohort_keys(sys_def.dimensions))

    for row in parsed:
        arc_label = (row.get("archetype") or "").strip()
        if not arc_label:
            continue  # Unmapped row — skip silently.
        arc_id = name_to_id.get(arc_label.lower())
        if arc_id is None and arc_label in archetypes:
            arc_id = arc_label  # Accept raw id too.
        if arc_id is None:
            invalid_archetypes.append(arc_label)
            continue
        ck = "|".join(row.get(n, "") for n in nad_names)
        if ck not in valid_keys:
            invalid_cohorts.append(ck)
            continue
        if ck in seen:
            continue
        sf = row.get("scaling_factor", 1.0)
        if not isinstance(sf, (int, float)) or sf <= 0:
            sf = 1.0
        seen.add(ck)
        entries.append({"cohort_key": ck, "archetype_id": arc_id, "scaling_factor": float(sf)})
        # Patch 4AK — parse Color column. Errors recorded but don't abort
        # the row's other data (archetype + scale still saved).
        color_raw = row.get("color", "") or ""
        normalized, is_error = _normalize_color(color_raw)
        if is_error:
            invalid_row_colors.append(f"{ck}: {color_raw}")
        elif normalized is not None:
            row_colors[ck] = normalized

    # An upload that resolves NOTHING must not overwrite what is there. Found
    # live: 51 rows whose archetype labels all failed to resolve were skipped
    # one by one, an empty mapping was built, and it replaced 51 good rows.
    # `rows_asserted` counts rows that NAMED an archetype -- a file of blank
    # archetype cells is the deliberate "clear all" workflow and stays allowed.
    from mapper.core.upload_guard import refuse_if_nothing_resolved

    # Explicit "" default, not a bare .get(): a row with no archetype cell
    # asserts nothing and is MEANT not to count, so the miss is the intended
    # semantics rather than a lookup that failed. Stating that here beats
    # declaring it in the silent-paths exemption list.
    rows_asserted = sum(1 for r in parsed if (r.get("archetype", "") or "").strip())
    refuse_if_nothing_resolved(
        rows_seen=rows_asserted,
        resolved=len(entries),
        what="cohort mapping",
        hint="Check the archetype names against this project's archetypes.",
    )

    from mapper.models.bom_schemas import CohortMappingEntry
    mapping = CohortMapping(
        mfa_system_id=system_id,
        mappings=[CohortMappingEntry(**e) for e in entries],
        row_colors=row_colors,
    )
    _proj_cohort_mappings(project)[system_id] = mapping
    dsm_storage.save_cohort_mappings(project, system_id, mapping)

    return CohortMappingResult(
        mapped_cohorts=len(entries),
        unmapped_cohorts=sorted(valid_keys - seen),
        invalid_cohorts=sorted(set(invalid_cohorts)),
        invalid_archetypes=sorted(set(invalid_archetypes)),
        invalid_row_colors=sorted(set(invalid_row_colors)),
    )


# ── Combined DSM × LCA ───────────────────────────────────────────────────────


@router.post("/dsm/systems/{system_id}/dsm-lca", response_model=DSMLCABatchResult)
async def run_dsm_lca(system_id: str, body: DSMLCARequest) -> DSMLCABatchResult:
    return await run_heavy(_run_dsm_lca_sync, system_id=system_id, body=body)


def _run_dsm_lca_sync(system_id: str, body: DSMLCARequest) -> DSMLCABatchResult:
    from mapper.core.compute_metrics import measure_compute
    meter = measure_compute()
    _get_system(system_id)
    project = _current_project()
    sim = _proj_results(project).get(system_id)
    if sim is None:
        raise HTTPException(
            status_code=400,
            detail="No simulation results yet. Run /dsm/systems/{id}/simulate first.",
        )
    mapping = _proj_cohort_mappings(project).get(system_id)
    if mapping is None or not mapping.mappings:
        raise HTTPException(
            status_code=400,
            detail="No cohort mappings set. POST /dsm/systems/{id}/cohort-mappings first.",
        )

    # Normalize methods: prefer ``methods`` (list); fall back to legacy ``method``.
    method_lists: list[list[str]]
    if body.methods:
        method_lists = [list(m) for m in body.methods if m]
    elif body.method:
        method_lists = [list(body.method)]
    else:
        raise HTTPException(status_code=400, detail="At least one method is required.")
    if not method_lists:
        raise HTTPException(status_code=400, detail="At least one method is required.")
    method_tuples = [tuple(m) for m in method_lists]

    if body.year_start is not None and body.year_end is not None and body.year_start > body.year_end:
        raise HTTPException(status_code=400, detail="year_start must be ≤ year_end.")

    archetypes = _proj_archetypes(project)
    # Validate every mapped archetype still exists and has all materials linked.
    cohort_to_archetype: dict[str, tuple[str, float]] = {}
    for entry in mapping.mappings:
        arc = archetypes.get(entry.archetype_id)
        if arc is None:
            raise HTTPException(
                status_code=400,
                detail=f"Archetype '{entry.archetype_id}' (mapped to {entry.cohort_key}) was deleted.",
            )
        unlinked = sum(1 for m in iter_all_materials(arc.bom) if m.ecoinvent_activity is None)
        if unlinked:
            raise HTTPException(
                status_code=400,
                detail=f"Archetype '{arc.name}' has {unlinked} unlinked material(s).",
            )
        cohort_to_archetype[entry.cohort_key] = (entry.archetype_id, entry.scaling_factor)

    # Resolve parameter expressions against the selected set (if any).
    from mapper.api import parameters as _parameters
    from mapper.core.parameter_engine import ParameterEngine, ParameterError
    from mapper.models.parameter_schemas import ParameterTable
    engine: ParameterEngine | None = None
    param_table: ParameterTable | None = None
    param_scenario: str | None = None
    if body.parameter_set_id:
        pset = _parameters.get_parameter_set(body.parameter_set_id, project)
        if pset is None:
            raise HTTPException(
                status_code=400,
                detail=f"Parameter set '{body.parameter_set_id}' not found",
            )
        # Legacy engine kept for subsystem dependency-rule resolution
        # (compute_subsystem_result); the pipeline gets the raw table + scenario
        # so time-varying (keyframe) parameters resolve per simulation year.
        engine = ParameterEngine(pset.parameters)
        param_scenario = body.parameter_set_id
    # OUTSIDE the branch: DSMLCAPipeline resolves iff it is handed a table, so
    # leaving this None for a falsy parameter_set_id would silently disable
    # resolution for the whole system-level run. Every UI path sends "Base"
    # (truthy), so this was latent rather than live -- but it is the same class
    # as the gates removed from lca.py and material_flows, and a direct API
    # call with parameter_set_id omitted would hit it.
    param_table = _parameters._table_for(project)

    # Discover dependent subsystems with user-defined cohort mappings so their
    # BOM impacts can be aggregated into the total (matches /impact/calculate).
    from mapper.api import subsystems as _subs
    from mapper.core.dsm_lca_engine import (
        aggregate_subsystem_results,
        build_subsystem_cohort_mapping,
    )
    from mapper.core.subsystem_engine import (
        compute_subsystem_result,
        subsystem_has_stock_source,
    )

    dep_subs = _subs.get_subsystems_for_system(system_id, project)
    sub_sim_results: dict[str, object] = {}
    sub_cohort_mappings: dict[str, dict[str, tuple[str, float]]] = {}
    setup_warnings: list[str] = []
    for sub_id, sub in dep_subs.items():
        if not subsystem_has_stock_source(sub):
            continue
        sub_mapping, unmapped = build_subsystem_cohort_mapping(sub)
        if unmapped:
            setup_warnings.append(
                f"Subsystem '{sub.name}': {len(unmapped)} unmapped archetype"
                f"{'s' if len(unmapped) != 1 else ''} excluded from calculation: "
                f"{', '.join(unmapped)}"
            )
        if not sub_mapping:
            continue
        for aid in {bom_id for bom_id, _ in sub_mapping.values()}:
            arc = archetypes.get(aid)
            if arc is None:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Dependent subsystem '{sub.name}' is mapped to archetype "
                        f"'{aid}' which does not exist in the BOM library."
                    ),
                )
            unlinked = sum(1 for m in iter_all_materials(arc.bom) if m.ecoinvent_activity is None)
            if unlinked:
                raise HTTPException(
                    status_code=400,
                    detail=f"Archetype '{arc.name}' has {unlinked} unlinked material(s).",
                )
        try:
            sub_sim = compute_subsystem_result(
                sub, _get_system(system_id), sim, engine,
                parameter_table=param_table, parameter_scenario=param_scenario,
            )
        except (ParameterError, ValueError) as e:
            raise HTTPException(
                status_code=400, detail=f"Dependent subsystem '{sub.name}': {e}"
            )
        sub_sim_results[sub_id] = sub_sim
        sub_cohort_mappings[sub_id] = sub_mapping

    try:
        persistent = PersistentLCARunner()

        def _pipeline(sim_result, cohort_map, subsystem_name=None):
            # A dependent subsystem tracks no ages: its vintage rows resolve
            # at the calendar year, and the pipeline names each in `warnings`.
            return DSMLCAPipeline(
                simulation_result=sim_result,
                archetypes=archetypes,
                cohort_mappings=cohort_map,
                methods=method_tuples,
                lca_runner=persistent,
                year_start=body.year_start,
                year_end=body.year_end,
                parameter_table=param_table,
                parameter_scenario=param_scenario,
                age_tracked=subsystem_name is None,
                subsystem_name=subsystem_name,
            )

        primary_pipeline = _pipeline(sim, cohort_to_archetype)
        primary_results = primary_pipeline.calculate(body.scope)
        setup_warnings.extend(primary_pipeline.warnings)
        if sub_sim_results:
            results_by_subsystem: dict[str, list[DSMLCAResult]] = {
                system_id: primary_results,
            }
            for sub_id, sub_sim in sub_sim_results.items():
                sub_pipeline = _pipeline(
                    sub_sim, sub_cohort_mappings[sub_id],
                    subsystem_name=dep_subs[sub_id].name,
                )
                results_by_subsystem[sub_id] = sub_pipeline.calculate(body.scope)
                setup_warnings.extend(
                    w for w in sub_pipeline.warnings if w not in setup_warnings
                )
            results = aggregate_subsystem_results(results_by_subsystem)
            for r in results:
                r.mfa_system_id = system_id
        else:
            results = primary_results
    except ParameterError as e:
        raise HTTPException(status_code=400, detail=f"Parameter resolution failed: {e}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # pragma: no cover
        raise HTTPException(status_code=500, detail=f"DSM×LCA failed: {e}")

    _proj_dsm_lca_results(project)[system_id] = results
    from mapper.core.authored_coverage import coverage_gaps, fleet_link_keys, uncertainty_notes

    _keys = fleet_link_keys(
        archetypes,
        [aid for aid, _ in cohort_to_archetype.values()]
        + [aid for m in sub_cohort_mappings.values() for aid, _ in m.values()],
        body.scope,
    )
    gaps, gap_warning = coverage_gaps(_keys, method_tuples, project)
    if gap_warning:
        setup_warnings.append(gap_warning)
    return DSMLCABatchResult(
        results=results,
        methods_calculated=len(results),
        year_start=body.year_start,
        year_end=body.year_end,
        warnings=setup_warnings,
        compute_metrics=meter.build(),
        coverage_gaps=gaps,
        authored_uncertainty=uncertainty_notes(_keys, project),
    )


@router.get("/dsm/systems/{system_id}/dsm-lca", response_model=DSMLCABatchResult)
async def get_dsm_lca(system_id: str) -> DSMLCABatchResult:
    _get_system(system_id)
    res = _proj_dsm_lca_results().get(system_id)
    if res is None:
        raise HTTPException(status_code=404, detail="No DSM × LCA results yet.")
    return DSMLCABatchResult(
        results=res, methods_calculated=len(res),
        # Recomputed, not cached: a static annotation from the cached run's
        # scope + methods and the current mappings. Omitting it would make a
        # rehydrated result read as if nothing were unspecified.
        coverage_gaps=_fleet_coverage_for_cached(system_id, res),
        authored_uncertainty=_fleet_uncertainty_for_cached(system_id, res),
    )


def _coverage_entry_for_cached(system_id: str, res: list):
    from mapper.core.coverage_export import CoverageEntry

    return CoverageEntry(None, _fleet_coverage_for_cached(system_id, res), [list(r.method) for r in res])


def _fleet_uncertainty_for_cached(system_id: str, res: list) -> list:
    if not res:
        return []
    from mapper.core.authored_coverage import uncertainty_notes

    return uncertainty_notes(_cached_fleet_keys(system_id, res), _current_project())


def _fleet_coverage_for_cached(system_id: str, res: list) -> list:
    if not res:
        return []
    from mapper.core.authored_coverage import coverage_gaps

    gaps, _warning = coverage_gaps(
        _cached_fleet_keys(system_id, res), [tuple(r.method) for r in res], _current_project(),
    )
    return gaps


def _cached_fleet_keys(system_id: str, res: list) -> set:
    """The keys a cached fleet run used, from the current mappings."""
    from mapper.api import subsystems as _subs
    from mapper.core.authored_coverage import fleet_link_keys
    from mapper.core.dsm_lca_engine import build_subsystem_cohort_mapping

    project = _current_project()
    mapping = _proj_cohort_mappings(project).get(system_id)
    ids = [e.archetype_id for e in (mapping.mappings if mapping else [])]
    for sub in _subs.get_subsystems_for_system(system_id, project).values():
        sub_map, _unmapped = build_subsystem_cohort_mapping(sub)
        ids += [aid for aid, _ in sub_map.values()]
    return fleet_link_keys(_proj_archetypes(project), ids, res[0].scope)


# ── DSM × LCA Excel export ───────────────────────────────────────────────────


def _short_method_label(method: list[str], among: list | None = None) -> str:
    """Column/row label for a method. NEVER a key -- see core.method_labels.

    ``among`` is the other methods on the same sheet. Given it, the label is
    disambiguated, because ``method[-1]`` is not unique: an EF v3.1 fleet run
    otherwise produces FOUR columns headed "global warming potential
    (GWP100)". The numbers under them were always correct and in request
    order, but a reader transcribing by column name cannot tell which climate
    variant they have taken.
    """
    if not method:
        return "method"
    if among:
        from mapper.core.method_labels import disambiguated_labels, display_indicator

        return disambiguated_labels(among).get(tuple(method), display_indicator(method))
    from mapper.core.method_labels import display_indicator

    return display_indicator(method)


def sanitize_filename_part(name: str, fallback: str = "file", max_len: int = 100) -> str:
    """THE sanitiser. One answer to "what is this name as a filename part?".

    There were four. `bom`, `dsm` and `parameters` each defined their own
    `_sanitize_filename`, and `build_export_filename` had a fourth inline. They
    agreed on ordinary names and diverged on the interesting ones:

        Fleet (EU)   ->  bom/dsm 'Fleet_EU'   parameters 'Fleet_EU_'   export 'Fleet_(EU)'

    Parentheses are KEPT. They are legal on every filesystem this ships to, and
    stripping them is lossy -- `Fleet (EU)` and `Fleet EU` are different systems
    and must not collide. This also preserves `build_export_filename`, already
    declared "the ONE Excel-export filename scheme", so every existing
    `_LCA.xlsx` / `_AESA.xlsx` export keeps its name.

    Rules: strip the characters filesystems actually reject (``/ \\ : * ? " < > |``),
    collapse whitespace runs to a single ``_``, trim leading/trailing ``_``,
    cap length. Case is PRESERVED -- lowercasing was the subsystem path's habit
    and made `Fueling Infrastructure` unrecognisable as the entity it names.
    """
    import re

    cleaned = re.sub(r'[/\\:*?"<>|]', "", name or "")
    cleaned = re.sub(r"\s+", "_", cleaned.strip()).strip("_")
    return (cleaned or fallback)[:max_len]


def build_template_filename(
    entity_name: str,
    artifact: str,
    *,
    suffix: str = "xlsx",
    template: bool = True,
    fallback: str = "entity",
) -> str:
    """``{Entity_Name}_{artifact}[_template].{suffix}`` -- entity FIRST.

    The same shape systems already produced for cohort mappings
    (``Car_Fleet_cohort_mappings_template.xlsx``) and that
    ``build_export_filename`` produces for exports (``Car_Fleet_LCA.xlsx``):
    name the thing, then say what the file is.

    Subsystems used to reverse it and lowercase the entity
    (``cohort_mapping_fueling_infrastructure_template.xlsx``), and the DSM
    system templates put the artifact first (``stock_template_Car_Fleet.xlsx``),
    so there were THREE conventions across one download menu. This is the one.

    NOT for ``{dimension}_labels.csv`` -- see the exemption in the tests.
    """
    return (
        f"{sanitize_filename_part(entity_name, fallback)}_{artifact}"
        f"{'_template' if template else ''}.{suffix}"
    )


def build_export_filename(
    system_name: str,
    subsystem_names: list[str],
    domain: str,
    *,
    max_base: int = 80,
) -> str:
    """The ONE Excel-export filename scheme, shared across every domain:

        ``{system}+{sub1}+{sub2}_{DOMAIN}.xlsx``

    - ``domain`` is a field acronym, exact casing: ``LCA`` (Static Background),
      ``pLCA`` (Prospective Background), ``AESA``, ``DSM``, ``MFA``.
    - No subsystems → ``{system}_{DOMAIN}.xlsx``.
    - Only ``subsystem_names`` that CONTRIBUTED results should be passed (the
      caller filters); empties are dropped here defensively.
    - Sanitise: spaces → ``_``; strip ``/ \\ : * ? " < > |``.
    - If the base (before ``_{DOMAIN}.xlsx``) exceeds ``max_base`` chars it
      collapses to ``{system}+{N}_subsystems_{DOMAIN}.xlsx``.
    - No date / timestamp / UUID / scenario count.

    The frontend ``buildExportFilename`` (src/utils/exportFilename.ts) is the
    byte-for-byte mirror of this — locked by a parity test on shared fixtures.
    """
    import re

    def _san(n: str) -> str:
        n = re.sub(r'[/\\:*?"<>|]', "", n or "")
        return re.sub(r"\s+", "_", n.strip())

    p = _san(system_name) or "system"
    subs = [x for x in (_san(s) for s in subsystem_names) if x]
    if not subs:
        base = p
    else:
        combined = f"{p}+{'+'.join(subs)}"
        base = combined if len(combined) <= max_base else f"{p}+{len(subs)}_subsystems"
    return f"{base}_{domain}.xlsx"


def contributing_subsystem_names(
    cohort_keys: Iterable[str], system_id: str, project: str,
) -> list[str]:
    """Names of the subsystems that own ≥1 cohort key in ``cohort_keys``.

    Subsystem cohorts are keyed ``<sub_id>::<cohort>`` by
    ``aggregate_subsystem_results``; the primary system's cohorts carry the
    ``<system_id>::`` prefix (or none). Returns the contributing subsystems'
    display names, sorted by subsystem id, empty when none contributed — so
    ``build_export_filename`` omits the subsystem segment.

    This is the ONE gatherer every export caller (LCA, pLCA, AESA, MFA, …) must
    route through, so the three inconsistent filenames that produced the
    original bug can't recur: LCA passes its ``DSMLCAResult`` cohort keys, pLCA
    its per-scenario result cohort keys, and AESA the per-boundary SR
    ``impact_by_cohort`` keys — all resolve identically here.
    """
    contrib = sorted({
        ck.split("::", 1)[0]
        for ck in cohort_keys
        if "::" in ck and ck.split("::", 1)[0] != system_id
    })
    if not contrib:
        return []
    from mapper.api import subsystems as _subs
    name_by_id = {
        sid: s.name
        for sid, s in _subs.get_subsystems_for_system(system_id, project).items()
    }
    return [name_by_id.get(sid, sid) for sid in contrib]


def _build_mfa_lca_workbook(
    system_name: str,
    results: list[DSMLCAResult],
    scope: str,
    selected_year: int | None,
    cohort_mapping: CohortMapping | None,
    archetypes: dict[str, Archetype],
    sim_counts: dict[int, dict[str, float]] | None,
    dims: list | None,
    *,
    elapsed_seconds: float | None = None,
    sim_result=None,
    system_id: str | None = None,
    subsystems: list | None = None,
    #: The RESULT's own compute stamp. ``results`` here are per-method
    #: ``DSMLCAResult`` sub-results, which carry no stamp of their own --
    #: duplicating one timestamp across N of them would be noise -- so the
    #: caller, which holds the ``ImpactAssessmentResult``, threads it in.
    computed_at: str | None = None,
    mapper_version: str | None = None,
    #: One ``CoverageEntry`` per result the workbook reports (two when a
    #: Static-vs-Projected compare sheet is added). None = the caller had no
    #: coverage record, and the workbook SAYS so rather than going silent.
    coverage_entries: list | None = None,
    #: Authored exchanges the run used, with the basis of each uncertainty.
    coverage_notes: list | None = None,
) -> Workbook:
    """Build a comprehensive XLSX workbook for Impact Assessment results.
    Designed for easy analysis in Excel (pivot tables, filtering).

    When subsystems are linked, the aggregated ``results`` carry
    subsystem-prefixed cohort keys (``<id>::<cohort>``). ``system_id`` +
    ``subsystems`` (each ``{"id", "name", "mappings": {cohort → (arc_id,
    scale)}}``) let the exporter strip the UUID prefix, resolve the correct
    archetype name (primary OR subsystem), label each row's owning System, and
    add a dedicated "By subsystem" sheet.
    """
    import datetime

    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)

    # ── Styles ─────────────────────────────────────────────────────────────────
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="3ECFCF")
    meta_font = Font(bold=True, color="374151")
    meta_val_font = Font(color="374151")

    def _num_fmt(v: float) -> str:
        """Pick number format for a value."""
        if v == 0:
            return "0.00"
        a = abs(v)
        if a < 0.01 or a > 1e6:
            return "0.00E+00"
        return "#,##0.00"

    SCI_FMT = "0.00E+00"
    INT_FMT = "#,##0"
    PCT_FMT = "0.00"

    # Cohort resolution (UUID strip / System / Archetype) is the shared, single
    # source of truth in ``cohort_export`` — the prospective multi-LCI export
    # uses the SAME resolver + sheet writers so the two can't diverge (the class
    # of bug that kept recurring). Alias the resolver's methods to the local
    # names the rest of this builder already uses.
    from mapper.api.cohort_export import (
        build_cohort_resolver,
        write_by_cohort_sheet,
        write_by_subsystem_sheet,
    )

    _resolver = build_cohort_resolver(
        system_name=system_name,
        system_id=system_id,
        cohort_mapping=cohort_mapping,
        subsystems=subsystems,
        archetypes=archetypes,
        dims=dims,
    )
    mapping_by_cohort = _resolver._mapping_by_cohort
    sub_by_id = _resolver._sub_by_id
    _split_prefix = _resolver.split_prefix
    _is_subsystem_cohort = _resolver.is_subsystem
    _system_for = _resolver.system_for
    _resolve_arc = _resolver.resolve_arc
    _split_cohort = _resolver.split_cohort
    dim_headers = _resolver.dim_headers
    n_dims = _resolver.n_dims

    def _style_header(ws, row_num: int = 1) -> None:
        for cell in ws[row_num]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

    def _autosize(ws, max_width: int = 40, sample_rows: int = 50) -> None:
        for col_idx, col_cells in enumerate(ws.columns, start=1):
            widest = 0
            for i, cell in enumerate(col_cells):
                if i >= sample_rows + 1:
                    break
                v = cell.value
                if v is not None:
                    widest = max(widest, min(max_width, len(str(v))))
            ws.column_dimensions[get_column_letter(col_idx)].width = max(12, widest + 2)

    def _apply_sci(ws, min_row, min_col, max_col) -> None:
        for row in ws.iter_rows(min_row=min_row, min_col=min_col, max_col=max_col):
            for cell in row:
                cell.number_format = SCI_FMT

    # Collect common data
    _methods = [r.method for r in results]
    labels = [_short_method_label(r.method, _methods) for r in results]
    units = [r.unit for r in results]
    years_set: set[int] = set()
    for r in results:
        for yr in r.years:
            years_set.add(yr.year)
    years_list = sorted(years_set)
    year_start_val = years_list[0] if years_list else None
    year_end_val = years_list[-1] if years_list else None
    stages_included = results[0].stages_included if results else []
    cohort_keys = sorted({
        ck for r in results for yr in r.years for ck in yr.impact_by_cohort
    })

    # Precompute archetype name per cohort — resolves primary AND subsystem
    # mappings, so subsystem rows (and prefixed primary rows) no longer show a
    # blank archetype.
    cohort_arc_name: dict[str, str] = {}
    cohort_arc_scale: dict[str, float] = {}
    for ck in cohort_keys:
        arc_id, scale = _resolve_arc(ck)
        cohort_arc_name[ck] = archetypes[arc_id].name if arc_id in archetypes else ""
        cohort_arc_scale[ck] = scale

    # Unique archetype names used (now includes subsystem archetypes → Summary
    # "Archetypes" count is correct).
    arc_names_set = sorted({n for n in cohort_arc_name.values() if n})

    # Subsystems that actually contributed cohorts to this export.
    contributing_sub_ids = sorted({
        _split_prefix(ck)[0] for ck in cohort_keys if _is_subsystem_cohort(ck)
    })
    contributing_sub_names = [
        sub_by_id.get(sid, {}).get("name") or sid for sid in contributing_sub_ids
    ]

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 1: Summary
    # ══════════════════════════════════════════════════════════════════════════
    ws = wb.create_sheet("Summary")
    ws.sheet_properties.tabColor = "3ECFCF"

    scope_labels = {"inflows": "Manufacturing", "stock": "Operation", "outflows": "End of Life", "all": "Full lifecycle"}
    _mprov = _mprov_mod.describe_results(results)
    meta_rows = [
        ("Project", system_name),
        ("Scope", scope_labels.get(scope, scope)),
        ("Stages included", ", ".join(stages_included) if stages_included else "—"),
        ("Year range", f"{year_start_val}–{year_end_val}" if year_start_val else "—"),
        ("Indicators calculated", len(results)),
        _mprov.meta_row(),
        ("Cohorts", len(cohort_keys)),
        ("Archetypes", len(arc_names_set)),
        ("Subsystems included", ", ".join(contributing_sub_names) if contributing_sub_names else "None"),
        *_provenance_rows(computed_at, mapper_version),
    ]
    if elapsed_seconds is not None:
        m, s = divmod(int(elapsed_seconds), 60)
        meta_rows.append(("Calculation time", f"{m}m {s}s" if m else f"{s}s"))
    from mapper import __version__ as _mapper_version
    meta_rows.append(("MApper version", _mapper_version))

    for label, value in meta_rows:
        ws.append([label, value])
        ws[ws.max_row][0].font = meta_font
        ws[ws.max_row][1].font = meta_val_font

    ws.append([])
    ws.append(["Indicator", "Method path", "Unit", "Cumulative impact", "Peak year", "Peak impact"])
    _style_header(ws, ws.max_row)
    data_start = ws.max_row + 1
    for res in results:
        ws.append([
            _short_method_label(res.method, _methods),
            " › ".join(res.method),
            res.unit,
            res.summary.total_impact,
            res.summary.peak_year,
            res.summary.peak_impact,
        ])
    _apply_sci(ws, data_start, 4, 4)
    _apply_sci(ws, data_start, 6, 6)

    _autosize(ws)
    ws.freeze_panes = "A2"

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 2: Annual totals
    # ══════════════════════════════════════════════════════════════════════════
    ws_at = wb.create_sheet("Annual totals")
    ws_at.sheet_properties.tabColor = "4A90D9"
    header = ["Year"] + [f"{l} ({u})" for l, u in zip(labels, units)]
    ws_at.append(header)
    _style_header(ws_at)
    for y in years_list:
        row: list = [y]
        for r in results:
            yr = next((v for v in r.years if v.year == y), None)
            row.append(yr.total_impact if yr else 0.0)
        ws_at.append(row)
    _apply_sci(ws_at, 2, 2, len(header))
    ws_at.freeze_panes = "B2"
    _autosize(ws_at)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 3: By indicator (annual, cumulative, YoY %)
    # ══════════════════════════════════════════════════════════════════════════
    ws_bi = wb.create_sheet("By indicator")
    ws_bi.sheet_properties.tabColor = "4A90D9"
    # Build header: Year | for each indicator: Annual | Cumulative | YoY %
    bi_header: list[str] = ["Year"]
    for l, u in zip(labels, units):
        bi_header.append(f"{l} ({u})")
        bi_header.append(f"{l} cumulative")
        bi_header.append(f"{l} YoY %")
    ws_bi.append(bi_header)
    _style_header(ws_bi)

    # Pre-compute year→total for each result
    year_totals_by_result: list[dict[int, float]] = []
    for r in results:
        d: dict[int, float] = {}
        for yr in r.years:
            d[yr.year] = yr.total_impact
        year_totals_by_result.append(d)

    for y in years_list:
        row: list = [y]
        for ri, r in enumerate(results):
            annual = year_totals_by_result[ri].get(y, 0.0)
            cumul = sum(year_totals_by_result[ri].get(yy, 0.0) for yy in years_list if yy <= y)
            prev_y = y - 1
            prev_val = year_totals_by_result[ri].get(prev_y, 0.0)
            yoy = ((annual - prev_val) / abs(prev_val) * 100.0) if prev_val else None
            row.extend([annual, cumul, yoy if yoy is not None else ""])
        ws_bi.append(row)

    for col_idx in range(2, len(bi_header) + 1):
        # Annual and cumulative columns get sci format, YoY gets %
        col_offset = (col_idx - 2) % 3  # 0=annual, 1=cumul, 2=yoy
        fmt = SCI_FMT if col_offset < 2 else PCT_FMT
        for row in ws_bi.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
            for cell in row:
                cell.number_format = fmt
    ws_bi.freeze_panes = "B2"
    _autosize(ws_bi)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 4: By fuel type (first non-age dimension)
    # ══════════════════════════════════════════════════════════════════════════
    if results and n_dims >= 1:
        ws_ft = wb.create_sheet("By fuel type")
        ws_ft.sheet_properties.tabColor = "4A90D9"
        primary_dim = dim_headers[0]
        ft_header = ["Year", primary_dim, "Vehicle count"] + [f"{l} ({u})" for l, u in zip(labels, units)]
        ws_ft.append(ft_header)
        _style_header(ws_ft)

        # Primary-system cohorts only — subsystem cohorts (e.g. charging
        # infrastructure) don't share the primary fuel dimension's semantics;
        # they get the dedicated "By subsystem" sheet instead.
        primary_cohort_keys = [ck for ck in cohort_keys if not _is_subsystem_cohort(ck)]
        primary_vals: set[str] = set()
        for ck in primary_cohort_keys:
            primary_vals.add(_split_cohort(ck)[0])
        primary_sorted = sorted(primary_vals)

        for y in years_list:
            ft_rows: list[tuple] = []
            for pv in primary_sorted:
                # Aggregate across cohorts that share this primary dim
                total_count = 0.0
                impacts: list[float] = [0.0] * len(results)
                for ck in primary_cohort_keys:
                    if _split_cohort(ck)[0] != pv:
                        continue
                    sc = (sim_counts or {}).get(y, {})
                    total_count += sc.get(ck, 0.0)
                    for ri, r in enumerate(results):
                        yr = next((v for v in r.years if v.year == y), None)
                        if yr:
                            impacts[ri] += yr.impact_by_cohort.get(ck, 0.0)
                ft_rows.append((y, pv, total_count, *impacts))
            # Sort by total impact of first indicator desc within this year
            ft_rows.sort(key=lambda r: abs(r[3]) if len(r) > 3 else 0, reverse=True)
            for r in ft_rows:
                ws_ft.append(list(r))

        for row in ws_ft.iter_rows(min_row=2, min_col=3, max_col=3):
            for cell in row:
                cell.number_format = INT_FMT
        _apply_sci(ws_ft, 2, 4, len(ft_header))
        ws_ft.freeze_panes = "C2"
        _autosize(ws_ft)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 5: By cohort (full granularity) — shared writer (single-scenario:
    # label None → no scenario column, byte-identical to the previous inline code)
    # ══════════════════════════════════════════════════════════════════════════
    write_by_cohort_sheet(wb, [(None, results)], _resolver, sim_counts, labels, units)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 6: By archetype
    # ══════════════════════════════════════════════════════════════════════════
    if results and arc_names_set:
        ws_arc = wb.create_sheet("By archetype")
        ws_arc.sheet_properties.tabColor = "4A90D9"
        arc_header = ["Year", "Archetype", "Vehicle count"] + [f"{l} ({u})" for l, u in zip(labels, units)]
        ws_arc.append(arc_header)
        _style_header(ws_arc)

        for y in years_list:
            sc = (sim_counts or {}).get(y, {})
            for an in arc_names_set:
                total_count = 0.0
                impacts: list[float] = [0.0] * len(results)
                for ck in cohort_keys:
                    if cohort_arc_name.get(ck) != an:
                        continue
                    total_count += sc.get(ck, 0.0)
                    for ri, r in enumerate(results):
                        yr = next((v for v in r.years if v.year == y), None)
                        if yr:
                            impacts[ri] += yr.impact_by_cohort.get(ck, 0.0)
                ws_arc.append([y, an, total_count, *impacts])

        for row in ws_arc.iter_rows(min_row=2, min_col=3, max_col=3):
            for cell in row:
                cell.number_format = INT_FMT
        _apply_sci(ws_arc, 2, 4, len(arc_header))
        ws_arc.freeze_panes = "C2"
        _autosize(ws_arc)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 7: By stage
    # ══════════════════════════════════════════════════════════════════════════
    if results and stages_included:
        ws_stg = wb.create_sheet("By stage")
        ws_stg.sheet_properties.tabColor = "4A90D9"
        if scope == "all" and len(stages_included) > 1:
            # For full lifecycle, show per-stage column. We don't have per-stage
            # breakdown in the results, so show the included stages as info.
            stg_header = ["Year", "Stage"] + [f"{l} ({u})" for l, u in zip(labels, units)]
            ws_stg.append(stg_header)
            _style_header(ws_stg)
            ws_stg.append([])
            ws_stg.append(["Per-stage breakdown requires running each scope separately."])
            ws_stg.append(["Stages included in this calculation: " + ", ".join(stages_included)])
            ws_stg.append([])
            ws_stg.append(["Showing fleet-level totals (all stages combined):"])
            ws_stg.append([])
            # Fall back to total per year
            for y in years_list:
                row: list = [y, ", ".join(stages_included)]
                for r in results:
                    yr = next((v for v in r.years if v.year == y), None)
                    row.append(yr.total_impact if yr else 0.0)
                ws_stg.append(row)
        else:
            # Single scope — one stage grouping
            stage_name = stages_included[0] if stages_included else scope_labels.get(scope, scope)
            stg_header = ["Year", "Stage"] + [f"{l} ({u})" for l, u in zip(labels, units)]
            ws_stg.append(stg_header)
            _style_header(ws_stg)
            for y in years_list:
                row = [y, stage_name]
                for r in results:
                    yr = next((v for v in r.years if v.year == y), None)
                    row.append(yr.total_impact if yr else 0.0)
                ws_stg.append(row)

        _apply_sci(ws_stg, 2, 3, len(stg_header))
        ws_stg.freeze_panes = "C2"
        _autosize(ws_stg)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet: By subsystem (only when subsystems contributed results) — shared
    # writer (single-scenario: no scenario column, same shape as before).
    # ══════════════════════════════════════════════════════════════════════════
    write_by_subsystem_sheet(wb, [(None, results)], _resolver, sim_counts, labels, units)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet: Cohort mappings (primary + subsystem, with a System column)
    # ══════════════════════════════════════════════════════════════════════════
    has_primary_cm = cohort_mapping is not None and cohort_mapping.mappings
    if has_primary_cm or contributing_sub_ids:
        ws_cm = wb.create_sheet("Cohort mappings")
        ws_cm.sheet_properties.tabColor = "4A90D9"
        # Additive: prepend a "System" column; existing dim + Archetype + Scaling
        # factor columns are preserved. Subsystem mapping rows are appended.
        cm_header = ["System"] + dim_headers + ["Archetype", "Scaling factor"]
        ws_cm.append(cm_header)
        _style_header(ws_cm)
        if cohort_mapping is not None:
            for entry in cohort_mapping.mappings:
                dim_vals = _split_cohort(entry.cohort_key)
                arc_name = archetypes[entry.archetype_id].name if entry.archetype_id in archetypes else entry.archetype_id
                ws_cm.append([system_name] + dim_vals + [arc_name, entry.scaling_factor])
        for sid in contributing_sub_ids:
            s = sub_by_id.get(sid, {})
            for cohort, (arc_id, scale) in (s.get("mappings") or {}).items():
                dim_vals = _split_cohort(cohort)
                arc_name = archetypes[arc_id].name if arc_id in archetypes else (arc_id or "—")
                ws_cm.append([s.get("name") or sid] + dim_vals + [arc_name, scale])
        ws_cm.freeze_panes = "A2"
        _autosize(ws_cm)

    # ══════════════════════════════════════════════════════════════════════════
    # Sheet 9: DSM fleet data
    # ══════════════════════════════════════════════════════════════════════════
    if sim_result is not None:
        ws_dsm = wb.create_sheet("DSM fleet data")
        ws_dsm.sheet_properties.tabColor = "4A90D9"

        # Collect all primary-dim values from stock for per-type columns
        primary_dim = dim_headers[0] if dim_headers else "Cohort"
        all_primaries: set[str] = set()
        for yr in sim_result.years:
            for ck in yr.stock:
                all_primaries.add(_split_cohort(ck)[0])
        primary_sorted_dsm = sorted(all_primaries)

        mfa_header = ["Year", "Total stock", "Total inflows", "Total outflows"]
        for pv in primary_sorted_dsm:
            mfa_header.append(f"Stock: {pv}")
        ws_dsm.append(mfa_header)
        _style_header(ws_dsm)

        for yr in sim_result.years:
            total_stock = sum(yr.stock.values())
            total_in = sum(yr.inflow.values())
            total_out = sum(yr.outflow.values())
            row: list = [yr.year, total_stock, total_in, total_out]
            for pv in primary_sorted_dsm:
                s = sum(v for ck, v in yr.stock.items() if _split_cohort(ck)[0] == pv)
                row.append(s)
            ws_dsm.append(row)

        for row in ws_dsm.iter_rows(min_row=2, min_col=2, max_col=len(mfa_header)):
            for cell in row:
                cell.number_format = INT_FMT
        ws_dsm.freeze_panes = "B2"
        _autosize(ws_dsm)

    from mapper.core.coverage_export import CoverageEntry, finalize_coverage
    finalize_coverage(wb, coverage_entries or [
        CoverageEntry(None, None, [list(r.method) for r in results])], notes=coverage_notes)
    _mprov_mod.add_method_sheet(wb, _mprov)
    return wb


@router.post("/dsm/systems/{system_id}/dsm-lca/export")
async def export_dsm_lca(system_id: str, year: int | None = None) -> Response:
    sys_def = _get_system(system_id)
    project = _current_project()
    results = _proj_dsm_lca_results(project).get(system_id)
    if not results:
        raise HTTPException(status_code=400, detail="No DSM × LCA results to export. Run a calculation first.")

    mapping = _proj_cohort_mappings(project).get(system_id)
    sim = _proj_results(project).get(system_id)
    sim_counts: dict[int, dict[str, float]] = {}
    if sim is not None:
        scope = results[0].scope
        for yr in sim.years:
            if scope == "inflows":
                sim_counts[yr.year] = dict(yr.inflow)
            elif scope == "outflows":
                sim_counts[yr.year] = dict(yr.outflow)
            else:
                sim_counts[yr.year] = dict(yr.stock)

    # Gather linked subsystems + their cohort mappings so the exporter can
    # resolve subsystem archetype names, label the owning system, and add the
    # By-subsystem sheet. `build_subsystem_cohort_mapping` yields
    # cohort → (archetype_id, scale).
    from mapper.api import subsystems as _subs
    from mapper.core.dsm_lca_engine import build_subsystem_cohort_mapping
    sub_export: list[dict] = []
    for sub_id, sub in _subs.get_subsystems_for_system(system_id, project).items():
        sub_map, _unmapped = build_subsystem_cohort_mapping(sub)
        sub_export.append({"id": sub_id, "name": sub.name, "mappings": sub_map})

    wb = _build_mfa_lca_workbook(
        system_name=sys_def.name,
        results=results,
        scope=results[0].scope,
        selected_year=year,
        cohort_mapping=mapping,
        archetypes=_proj_archetypes(project),
        sim_counts=sim_counts,
        dims=list(sys_def.dimensions),
        sim_result=sim,
        system_id=system_id,
        subsystems=sub_export,
        # This route computes and exports in one call, so the stamp is now.
        **_run_stamp(),
        coverage_entries=[_coverage_entry_for_cached(system_id, results)],
        coverage_notes=_fleet_uncertainty_for_cached(system_id, results),
    )
    scope = results[0].scope
    # Subsystems that actually contributed cohorts to the aggregated results —
    # shared gatherer so LCA / pLCA / AESA filenames can't drift.
    _contrib_names = contributing_subsystem_names(
        (ck for r in results for yr in r.years for ck in yr.impact_by_cohort),
        system_id, project,
    )
    filename = build_export_filename(sys_def.name, _contrib_names, "LCA")
    return excel_response(wb, filename, kind="data")


# ── Material Flows ──────────────────────────────────────────────────────────


@router.post("/dsm/systems/{system_id}/material-flows", response_model=MaterialFlowResult)
async def material_flows(system_id: str, body: MaterialFlowRequest) -> MaterialFlowResult:
    return await run_heavy(_material_flows_sync, system_id=system_id, body=body)


def _material_flows_sync(system_id: str, body: MaterialFlowRequest) -> MaterialFlowResult:
    from mapper.core.compute_metrics import measure_compute
    meter = measure_compute()
    _get_system(system_id)
    project = _current_project()
    # Patch 4M — when ``dsm_scenario_id`` is set, run a fresh sim for
    # that scenario via the same helper Impact Assessment uses for
    # multi-DSM fan-out (Patch 2E.1). When unset, read the cached
    # active-scenario sim — full backward compat with the pre-Patch-4M
    # behavior every existing single-scenario caller relies on.
    if body.dsm_scenario_id is not None:
        from mapper.api.dsm import simulate_for_scenario
        # Same binding as /impact/calculate: the case reaches the DSM sim,
        # not just the archetype resolution below.
        sim = simulate_for_scenario(
            system_id, body.dsm_scenario_id, body.parameter_scenario
        )
    else:
        sim = _proj_results(project).get(system_id)
    if sim is None:
        raise HTTPException(
            status_code=400,
            detail="No simulation results yet. Run /dsm/systems/{id}/simulate first.",
        )
    mapping = _proj_cohort_mappings(project).get(system_id)
    if mapping is None or not mapping.mappings:
        raise HTTPException(
            status_code=400,
            detail="No cohort mappings set. Configure cohort mappings in Impact Assessment first.",
        )
    if body.year_start is not None and body.year_end is not None and body.year_start > body.year_end:
        raise HTTPException(status_code=400, detail="year_start must be <= year_end.")

    # Patch 4M — parameter scenario resolution. When the scenario name
    # is set (and not "Base"), apply the parameter engine to clone each
    # archetype with resolved quantity expressions before flowing
    # through ``compute_material_flows``. Mirrors single-product LCA's
    # ``calculate_archetype`` (lca.py) pattern. ``None`` / "Base" keeps
    # base values — full backward compat.
    archetypes_raw = _proj_archetypes(project)
    from mapper.api.parameters import _table_for
    from mapper.core.bom_engine import resolve_archetype_with_engine
    from mapper.core.parameter_engine import ParameterEngine, ParameterError

    from mapper.api.parameters import validate_parameter_scenarios

    table = _table_for(project)
    validate_parameter_scenarios(body.parameter_scenario, project)
    # Resolve ALWAYS. The scenario selects which values to substitute, never
    # whether to substitute. This used to skip resolution for None and "Base"
    # under the comment "None / 'Base' keeps base values" -- which is false: a
    # BOM row whose Quantity is an expression is imported with quantity = 1.0
    # as a placeholder, so skipping does not keep the base values, it keeps 1.0.
    # On the WP5 fleet that made every use-phase flow report the VEHICLE COUNT
    # as kilograms: 1,962,976 "kg" of petrol in 2025 was 1.0 x 1,962,976 cars.
    try:
        engine = ParameterEngine(table, scenario=body.parameter_scenario)
        archetypes = {
            aid: resolve_archetype_with_engine(arc, engine)
            for aid, arc in archetypes_raw.items()
        }
    except ParameterError as e:
        raise HTTPException(
            status_code=400,
            detail=f"Parameter resolution failed: {e}",
        )
    cohort_to_archetype: dict[str, tuple[str, float]] = {}
    for entry in mapping.mappings:
        if entry.archetype_id not in archetypes:
            continue
        cohort_to_archetype[entry.cohort_key] = (entry.archetype_id, entry.scaling_factor)

    sys_def = _get_system(system_id)

    # Discover dependent subsystems and compute their flows too.
    from mapper.api import subsystems as _subs
    from mapper.core.dsm_lca_engine import build_subsystem_cohort_mapping
    from mapper.core.subsystem_engine import (
        compute_subsystem_result,
        subsystem_has_stock_source,
    )
    from mapper.models.bom_schemas import SubsystemRef

    dep_subs = _subs.get_subsystems_for_system(system_id, project)
    setup_warnings: list[str] = []
    sub_runs: list[tuple[str, str, object, dict[str, tuple[str, float]]]] = []
    for sub_id, sub in dep_subs.items():
        if not subsystem_has_stock_source(sub):
            continue
        sub_mapping, unmapped = build_subsystem_cohort_mapping(sub)
        if unmapped:
            setup_warnings.append(
                f"Subsystem '{sub.name}': {len(unmapped)} unmapped archetype"
                f"{'s' if len(unmapped) != 1 else ''} excluded from material flows: "
                f"{', '.join(unmapped)}"
            )
        if not sub_mapping:
            continue
        missing = [aid for aid, _ in sub_mapping.values() if aid not in archetypes]
        if missing:
            setup_warnings.append(
                f"Subsystem '{sub.name}': archetypes not in library, skipped: {', '.join(sorted(set(missing)))}"
            )
            continue
        try:
            sub_sim = compute_subsystem_result(sub, sys_def, sim, None)
        except ValueError as e:
            setup_warnings.append(f"Subsystem '{sub.name}': {e}")
            continue
        sub_runs.append((sub_id, sub.name, sub_sim, sub_mapping))

    try:
        primary = compute_material_flows(
            sim=sim,
            archetypes=archetypes,
            cohort_mappings=cohort_to_archetype,
            scope=body.scope,
            year_start=body.year_start,
            year_end=body.year_end,
            group_by=body.group_by,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    setup_warnings.extend(primary.warnings)

    subsystems_meta: list[SubsystemRef] = []
    if sub_runs:
        subsystems_meta.append(SubsystemRef(id=system_id, name=sys_def.name))

    merged_materials = list(primary.materials)
    stage_set: set[str] = set(primary.stages_included)
    stages_out: list[str] = list(primary.stages_included)
    year_min = primary.year_start
    year_max = primary.year_end

    for sub_id, sub_name, sub_sim, sub_mapping in sub_runs:
        try:
            sub_result = compute_material_flows(
                sim=sub_sim,
                archetypes=archetypes,
                cohort_mappings=sub_mapping,
                scope=body.scope,
                year_start=body.year_start,
                year_end=body.year_end,
                group_by=body.group_by,
                age_tracked=False,
                subsystem_name=sub_name,
            )
        except ValueError as e:
            setup_warnings.append(f"Subsystem '{sub_name}': {e}")
            continue
        setup_warnings.extend(w for w in sub_result.warnings if w not in setup_warnings)
        subsystems_meta.append(SubsystemRef(id=sub_id, name=sub_name))
        for m in sub_result.materials:
            m.subsystem_id = sub_id
            m.subsystem_name = sub_name
            merged_materials.append(m)
        for s in sub_result.stages_included:
            if s not in stage_set:
                stage_set.add(s)
                stages_out.append(s)
        if sub_result.materials:
            year_min = min(year_min, sub_result.year_start)
            year_max = max(year_max, sub_result.year_end)

    merged_materials.sort(key=lambda s: sum(s.values.values()), reverse=True)

    # Unit-count context from the DSM simulation result. Maps scope → which
    # YearResult surface to read. "all" folds everything into stock (the
    # operating-fleet count) as a sensible default for the full-lifecycle view.
    scope_attr = {
        "inflows": "inflow",
        "stock": "stock",
        "outflows": "outflow",
        "all": "stock",
    }.get(primary.scope, "stock")
    system_units_by_year: dict[int, float] = {}
    # Key by archetype *name* (not id) so frontend can index it with
    # ``MaterialSeries.name`` under group_by="archetype".
    archetype_units_by_year: dict[str, dict[int, float]] = {}
    for yr in sim.years:
        if yr.year < year_min or yr.year > year_max:
            continue
        per_cohort = getattr(yr, scope_attr, {}) or {}
        system_units_by_year[yr.year] = float(sum(per_cohort.values()))
        for ck, count in per_cohort.items():
            archetype_id = cohort_to_archetype.get(ck, (ck, 1.0))[0]
            arc = archetypes.get(archetype_id)
            arc_key = arc.name if arc else archetype_id
            bucket = archetype_units_by_year.setdefault(arc_key, {})
            bucket[yr.year] = bucket.get(yr.year, 0.0) + float(count)

    return MaterialFlowResult(
        **_run_stamp(),
        scope=primary.scope,
        stages_included=stages_out,
        year_start=year_min,
        year_end=year_max,
        group_by=primary.group_by,
        materials=merged_materials,
        elapsed_seconds=primary.elapsed_seconds,
        subsystems=subsystems_meta,
        warnings=setup_warnings,
        compute_metrics=meter.build(),
        unit_name=sys_def.unit_name or "units",
        system_units_by_year=system_units_by_year,
        archetype_units_by_year=archetype_units_by_year,
    )


@router.post(
    "/dsm/systems/{system_id}/material-flows-multi",
    response_model=MultiMaterialFlowResult,
)
async def material_flows_multi(
    system_id: str, body: MaterialFlowMultiRequest,
) -> MultiMaterialFlowResult:
    """Patch 4M — multi-axis fan-out for Material Flows.

    One axis at a time (axisConflict). Server-side sync loop:
    each scenario in the chosen axis spawns a single
    ``compute_material_flows`` call (same code path as the legacy
    single-result endpoint, just with the per-scenario in-task
    fields set on the cloned request body). Returns the assembled
    envelope; the frontend renders a scenario tab bar above the
    result table to switch between runs.

    LCI scenarios are deliberately not an axis here — MFA tracks
    physical material throughputs, which don't depend on the
    background LCI database. See CLAUDE.md "Material Flows axes".
    """
    import time as _time
    dsm_ids = body.dsm_scenario_ids or []
    param_ids = body.parameter_scenarios or []
    if dsm_ids and param_ids:
        raise HTTPException(
            status_code=400,
            detail=(
                "Cannot fan out across DSM and parameter axes "
                "simultaneously (axisConflict). Pick one axis at a time."
            ),
        )
    if not dsm_ids and not param_ids:
        raise HTTPException(
            status_code=400,
            detail=(
                "At least one of dsm_scenario_ids / parameter_scenarios "
                "must be non-empty."
            ),
        )

    # Validate every case before running any -- a typo in position 3 must not
    # leave two runs' worth of output already assembled under wrong labels.
    from mapper.api.parameters import validate_parameter_scenarios

    validate_parameter_scenarios(param_ids)

    axis = "dsm" if dsm_ids else "parameter"
    runs: list[MaterialFlowScenarioRun] = []
    t0 = _time.perf_counter()

    if axis == "dsm":
        # Resolve scenario labels up front so the envelope is
        # self-contained for the frontend tab bar — no follow-up
        # round trip to the DSM scenario list endpoint.
        from mapper.api.dsm import _get_or_create_state
        state = _get_or_create_state(system_id)
        label_by_id: dict[str, str] = {}
        for sc in state.scenarios:
            label_by_id[sc.id] = sc.name
        for sid in dsm_ids:
            if sid not in label_by_id:
                raise HTTPException(
                    status_code=404,
                    detail=f"DSM scenario '{sid}' not found on system '{system_id}'.",
                )
            sub_body = MaterialFlowRequest(
                scope=body.scope,
                year_start=body.year_start,
                year_end=body.year_end,
                group_by=body.group_by,
                dsm_scenario_id=sid,
                parameter_scenario=None,
            )
            sub_result = await material_flows(system_id, sub_body)
            runs.append(MaterialFlowScenarioRun(
                axis="dsm",
                scenario_id=sid,
                scenario_label=label_by_id[sid],
                result=sub_result,
            ))
    else:  # parameter axis
        for pid in param_ids:
            sub_body = MaterialFlowRequest(
                scope=body.scope,
                year_start=body.year_start,
                year_end=body.year_end,
                group_by=body.group_by,
                dsm_scenario_id=None,
                parameter_scenario=pid,
            )
            sub_result = await material_flows(system_id, sub_body)
            runs.append(MaterialFlowScenarioRun(
                axis="parameter",
                scenario_id=pid,
                scenario_label=pid,  # parameter scenario name == its label
                result=sub_result,
            ))

    elapsed = _time.perf_counter() - t0
    return MultiMaterialFlowResult(axis=axis, runs=runs, elapsed_seconds=elapsed)


@router.get("/dsm/systems/{system_id}/material-flows/export")
async def export_material_flows(
    system_id: str,
    scope: str = "stock",
    year_start: int | None = None,
    year_end: int | None = None,
) -> Response:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sys_def = _get_system(system_id)
    project = _current_project()
    sim = _proj_results(project).get(system_id)
    if sim is None:
        raise HTTPException(status_code=400, detail="No simulation results.")
    mapping = _proj_cohort_mappings(project).get(system_id)
    if mapping is None or not mapping.mappings:
        raise HTTPException(status_code=400, detail="No cohort mappings set.")

    archetypes = _proj_archetypes(project)
    cohort_to_archetype: dict[str, tuple[str, float]] = {}
    for entry in mapping.mappings:
        if entry.archetype_id not in archetypes:
            continue
        cohort_to_archetype[entry.cohort_key] = (entry.archetype_id, entry.scaling_factor)

    result = compute_material_flows(
        sim=sim,
        archetypes=archetypes,
        cohort_mappings=cohort_to_archetype,
        scope=scope,
        year_start=year_start,
        year_end=year_end,
        group_by="material",
    )

    # Pre-compute unit counts aligned to the export scope — used on the Summary
    # sheet and the long-format "By Archetype" sheet.
    scope_attr = {
        "inflows": "inflow",
        "stock": "stock",
        "outflows": "outflow",
        "all": "stock",
    }.get(scope, "stock")
    unit_label = (sys_def.unit_name or "units").strip() or "units"
    system_units_by_year_exp: dict[int, float] = {}
    archetype_units_by_year_exp: dict[str, dict[int, float]] = {}
    for yr in sim.years:
        if yr.year < result.year_start or yr.year > result.year_end:
            continue
        per_cohort = getattr(yr, scope_attr, {}) or {}
        system_units_by_year_exp[yr.year] = float(sum(per_cohort.values()))
        for ck, count in per_cohort.items():
            archetype_id = cohort_to_archetype.get(ck, (ck, 1.0))[0]
            bucket = archetype_units_by_year_exp.setdefault(archetype_id, {})
            bucket[yr.year] = bucket.get(yr.year, 0.0) + float(count)

    # ── Build workbook ──────────────────────────────────────────────────────
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="2D8A8A")
    num_fmt = "#,##0.00"

    def _auto(ws) -> None:
        for col_idx, col_cells in enumerate(ws.columns, start=1):
            widest = 0
            for cell in col_cells:
                if cell.value is not None:
                    widest = max(widest, min(60, len(str(cell.value))))
            ws.column_dimensions[get_column_letter(col_idx)].width = max(12, widest + 2)

    wb = Workbook()
    wb.remove(wb.active)

    # Sheet 1: Summary
    ws = wb.create_sheet("Summary", 0)
    ws.append(["Material Flows Export"])
    ws.append([])
    ws.append(["System", sys_def.name])
    ws.append(["Scope", result.scope])
    ws.append(["Years", f"{result.year_start} - {result.year_end}"])
    ws.append(["Stages included", ", ".join(result.stages_included)])
    ws.append(["Materials", len(result.materials)])
    ws.append([f"Unit label ({unit_label})", unit_label])
    total_units_start = system_units_by_year_exp.get(result.year_start, 0.0)
    total_units_end = system_units_by_year_exp.get(result.year_end, 0.0)
    ws.append([f"Total {unit_label} ({result.year_start})", total_units_start])
    ws.append([f"Total {unit_label} ({result.year_end})", total_units_end])
    ws.append(["Elapsed (s)", result.elapsed_seconds])
    for cell in ws[1]:
        if cell.value:
            cell.font = Font(bold=True, size=14)
    _auto(ws)

    # Sheet 2: Annual Totals (material × year pivot)
    years = sorted({yr for m in result.materials for yr in m.values})
    if years:
        ws = wb.create_sheet("Annual Totals")
        header = ["Material", "Unit", "Stage", "Component"] + [str(y) for y in years] + ["Total"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for m in result.materials:
            row = [m.name, m.unit, m.stage, m.component]
            total = 0.0
            for y in years:
                v = m.values.get(y, 0.0)
                row.append(v)
                total += v
            row.append(total)
            ws.append(row)
        ws.freeze_panes = "E2"
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=len(header)):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 3: By Component (aggregate)
    comp_result = compute_material_flows(
        sim=sim, archetypes=archetypes, cohort_mappings=cohort_to_archetype,
        scope=scope, year_start=year_start, year_end=year_end, group_by="component",
    )
    if years and comp_result.materials:
        ws = wb.create_sheet("By Component")
        header = ["Component", "Unit"] + [str(y) for y in years] + ["Total"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for m in comp_result.materials:
            row: list = [m.name, m.unit]
            total = 0.0
            for y in years:
                v = m.values.get(y, 0.0)
                row.append(v)
                total += v
            row.append(total)
            ws.append(row)
        ws.freeze_panes = "C2"
        for row in ws.iter_rows(min_row=2, min_col=3, max_col=len(header)):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 4: By Archetype
    if years:
        ws = wb.create_sheet("By Archetype")
        header = ["Material", "Archetype", "Unit"] + [str(y) for y in years] + ["Total"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for m in result.materials:
            for arc_name, arc_years in sorted(m.by_archetype.items()):
                row: list = [m.name, arc_name, m.unit]
                total = 0.0
                for y in years:
                    v = arc_years.get(y, 0.0)
                    row.append(v)
                    total += v
                row.append(total)
                ws.append(row)
        ws.freeze_panes = "D2"
        for row in ws.iter_rows(min_row=2, min_col=4, max_col=len(header)):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 5: Evolution Rates
    evolving = [m for m in result.materials if m.evolution_method]
    if evolving:
        ws = wb.create_sheet("Evolution Rates")
        header = ["Material", "Unit", "Method", "Rate"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for m in evolving:
            rate_str = f"{m.evolution_rate:+.2%}" if m.evolution_rate is not None else ""
            ws.append([m.name, m.unit, m.evolution_method, rate_str])
        _auto(ws)

    # Sheet 6: By Material (long) — one row per (year, material).
    if years:
        ws = wb.create_sheet("By Material (long)")
        header = ["Year", "Scope", "Material", "Unit", "Stage", "Component", "Value"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for y in years:
            for m in result.materials:
                v = m.values.get(y, 0.0)
                if v == 0:
                    continue
                ws.append([y, result.scope, m.name, m.unit, m.stage, m.component, v])
        ws.freeze_panes = "A2"
        for row in ws.iter_rows(min_row=2, min_col=7, max_col=7):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 7: By Component (long)
    if years and comp_result.materials:
        ws = wb.create_sheet("By Component (long)")
        header = ["Year", "Scope", "Component", "Unit", "Value"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for y in years:
            for m in comp_result.materials:
                v = m.values.get(y, 0.0)
                if v == 0:
                    continue
                ws.append([y, result.scope, m.name, m.unit, v])
        ws.freeze_panes = "A2"
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 8: By Stage (long) — kg per stage per year, plus a system-wide
    # stage split. Stage grouping folds all materials into the stage buckets
    # the compute engine emits.
    stage_result = compute_material_flows(
        sim=sim, archetypes=archetypes, cohort_mappings=cohort_to_archetype,
        scope=scope, year_start=year_start, year_end=year_end, group_by="stage",
    )
    if years and stage_result.materials:
        ws = wb.create_sheet("By Stage (long)")
        header = ["Year", "Scope", "Stage", "Unit", "Value"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for y in years:
            for m in stage_result.materials:
                v = m.values.get(y, 0.0)
                if v == 0:
                    continue
                ws.append([y, result.scope, m.name, m.unit, v])
        ws.freeze_panes = "A2"
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 9: By Archetype (long) — year × archetype × kg PLUS unit counts
    # from the DSM simulation. One "Units" column captures the product-level
    # count for the selected scope (inflows/stock/outflows).
    if years:
        ws = wb.create_sheet("By Archetype (long)")
        header = ["Year", "Scope", "Archetype", "Material", "Unit", "Value", f"Units ({unit_label})"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for y in years:
            for m in result.materials:
                for arc_name, arc_years in sorted(m.by_archetype.items()):
                    v = arc_years.get(y, 0.0)
                    if v == 0:
                        continue
                    arc_units = archetype_units_by_year_exp.get(arc_name, {}).get(y, 0.0)
                    ws.append([y, result.scope, arc_name, m.name, m.unit, v, arc_units])
        ws.freeze_panes = "A2"
        for row in ws.iter_rows(min_row=2, min_col=6, max_col=7):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    # Sheet 10: Unit Counts — system-wide product counts per year for the
    # selected scope. Small sheet, but makes the "context" explicit so users
    # don't have to cross-reference the DSM simulation export.
    if system_units_by_year_exp:
        ws = wb.create_sheet("Unit Counts")
        header = ["Year", "Scope", f"System {unit_label}"]
        ws.append(header)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for y in sorted(system_units_by_year_exp):
            ws.append([y, scope, system_units_by_year_exp[y]])
        for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
            for cell in row:
                cell.number_format = num_fmt
        _auto(ws)

    filename = build_export_filename(sys_def.name, [], "MFA")
    return excel_response(wb, filename, kind="data")


# Useful for cleanup if the user deletes the parent DSM system from another router.
def purge_system(system_id: str) -> None:
    # Called from dsm.delete_system after the system is already removed from the
    # current project's stores. Clean any cohort mappings / DSM-LCA results for
    # this system across every project (the system id is unique per project in
    # practice, but cheap to sweep all).
    for proj_map in _cohort_mappings.values():
        proj_map.pop(system_id, None)
    for proj_res in _dsm_lca_results.values():
        proj_res.pop(system_id, None)


# ── Excel export / import ────────────────────────────────────────────────────
# Each row represents a BOM node. "Parent" is the direct parent component's
# name (scoped to the current Stage). Empty parent means the row IS a stage
# root — Name becomes the stage root's name.


_BOM_COLUMNS = [
    "Stage",
    "Scope",
    "Basis",
    "Parent",
    "Name",
    "Type",
    "Quantity",
    "Unit",
    "Ecoinvent Database",
    "Ecoinvent Code",
    "Ecoinvent Name",
    "Ecoinvent Location",
    # Free-text provenance for the row. Round-trips so a modelling assumption
    # survives an export/re-import cycle -- the note is the whole point.
    "Description",
    # Fleet time basis per row: 'calendar' or 'vintage'; blank inherits from
    # the nearest ancestor, else the stage default.
    "Time Basis",
    "Evolution Method",
    "Learning Rate",
    "Rebound Rate",
    "Base Year",
    "Milestone Years",
    "Milestone Values",
    "Rebound Applies To Stages",
    # Monte Carlo pedigree, per row. Six columns rather than one packed string
    # so a spreadsheet can sort, filter and fill-down them individually --
    # which is the whole reason the bulk route is Excel and not the UI.
    "Pedigree Reliability",
    "Pedigree Completeness",
    "Pedigree Temporal",
    "Pedigree Geographical",
    "Pedigree Technological",
    "Basic Variance",
]

#: Workbook column -> pedigree indicator key. The keys are the ones bw2io
#: writes into an exchange's own ``pedigree`` dict, so a foreground score and a
#: background one are directly comparable.
_PEDIGREE_COLUMNS = {
    "Pedigree Reliability": "reliability",
    "Pedigree Completeness": "completeness",
    "Pedigree Temporal": "temporal correlation",
    "Pedigree Geographical": "geographical correlation",
    "Pedigree Technological": "further technological correlation",
}


def _format_milestones(ms: list[QuantityMilestone]) -> tuple[str, str]:
    """Serialize milestones as two parallel ``;``-separated strings."""
    ordered = sorted(ms, key=lambda m: m.year)
    years = ";".join(str(m.year) for m in ordered)
    values = ";".join(f"{m.quantity:g}" for m in ordered)
    return years, values


def _parse_milestones(years_str: str, values_str: str) -> list[QuantityMilestone]:
    """Inverse of ``_format_milestones``. Empty input returns []."""
    if not years_str or not values_str:
        return []
    ys = [t.strip() for t in years_str.replace(",", ";").split(";") if t.strip()]
    vs = [t.strip() for t in values_str.replace(",", ";").split(";") if t.strip()]
    out: list[QuantityMilestone] = []
    for y, v in zip(ys, vs):
        try:
            out.append(QuantityMilestone(year=int(float(y)), quantity=float(v)))
        except (TypeError, ValueError):
            continue
    return sorted(out, key=lambda m: m.year)


def _walk_for_export(
    node: BOMNode,
    stage: str,
    parent_name: str,
    rows: list[list],
    stage_scope: str = "",
    stage_basis: str = "",
) -> None:
    link = node.ecoinvent_activity
    ev = node.evolution
    # Materials always advertise an evolution method ("fixed" when absent) so
    # readers can tell at a glance that the field is wired; components leave
    # the column empty since they can't carry evolution.
    if node.node_type == "material":
        ev_method = ev.method if ev else "fixed"
    else:
        ev_method = ""
    ev_lr = ev.learning_rate if (ev and ev.method == "learning_rate" and ev.learning_rate is not None) else ""
    ev_rb = ev.rebound_rate if (ev and ev.method == "rebound_effect" and ev.rebound_rate is not None) else ""
    ev_base = ev.base_year if (ev and ev.method in ("learning_rate", "rebound_effect")) else ""
    ms_years, ms_values = "", ""
    if ev and ev.method == "milestones" and ev.milestones:
        ms_years, ms_values = _format_milestones(ev.milestones)
    rb_stages = (
        ";".join(ev.applies_to_stages)
        if (ev and ev.method == "rebound_effect" and ev.applies_to_stages)
        else ""
    )
    # Scope is only emitted on the stage root row (parent_name == "").
    scope_cell = stage_scope if not parent_name else ""
    # Basis likewise rides on the stage root row only. Round-tripping it is what
    # lets an exported workbook carry the declaration back in.
    basis_cell = (stage_basis.replace("_", " ") if stage_basis else "") if not parent_name else ""
    # Preserve parameter expressions across round-trip: if the node was
    # defined with an expression, emit the expression string rather than the
    # last-resolved numeric value.
    quantity_cell = node.quantity_expression if node.quantity_expression else node.quantity
    # Pedigree round-trips so an in-app edit survives a re-import. An
    # unscored row writes blanks, which import back as unscored -- the
    # column's presence must never turn an unscored row into a scored one.
    unc = node.uncertainty
    ped = (unc.pedigree or {}) if unc else {}
    ped_cells = [ped.get(key, "") for key in _PEDIGREE_COLUMNS.values()]
    basic_cell = unc.basic_variance if (unc and unc.pedigree) else ""
    rows.append([
        stage,
        scope_cell,
        basis_cell,
        parent_name,
        node.name,
        node.node_type,
        quantity_cell,
        node.unit,
        link.database if link else "",
        link.code if link else "",
        link.name if link else "",
        link.location if link else "",
        node.description or "",
        node.time_basis or "",
        ev_method,
        ev_lr,
        ev_rb,
        ev_base,
        ms_years,
        ms_values,
        rb_stages,
        *ped_cells,
        basic_cell,
    ])
    if node.children:
        for child in node.children:
            _walk_for_export(child, stage, node.name, rows, stage_scope, stage_basis)


def _assert_exportable(arc: Archetype) -> None:
    """Refuse to export an archetype the workbook format cannot express.

    The BOM sheet has no way to say "this row is a reference to another
    archetype". Exporting one anyway would write out the child's SPLICED rows
    (or nothing at all), and re-importing would produce a flattened copy that
    no longer tracks the child -- silent loss of the composition, in a file the
    user believes is a faithful round trip. That is the same class as every
    other silent-loss defect this month, so it fails loudly instead.
    """
    if getattr(arc, "includes", None):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Archetype '{arc.name}' references "
                f"{len(arc.includes)} other archetype(s) and cannot be written "
                f"to the BOM workbook: the sheet format has no reference row, "
                f"so the export would silently flatten the composition. Export "
                f"the referenced archetypes separately, or use project "
                f"export/import, which carries references intact."
            ),
        )


def _build_export_workbook(arc: Archetype) -> Workbook:
    _assert_exportable(arc)
    wb = Workbook()
    bom_ws = wb.active
    bom_ws.title = "BOM"
    bom_ws.append(_BOM_COLUMNS)

    rows: list[list] = []
    for root in arc.bom:
        # Stage root itself has empty parent; children use root.name as parent.
        _walk_for_export(root, root.name, "", rows, stage_scope=root.scope or "",
                         stage_basis=root.basis or "")
    for r in rows:
        bom_ws.append(r)

    # Summary sheet
    summary_ws = wb.create_sheet("Summary")
    summary_ws.append(["Field", "Value"])
    summary_ws.append(["Name", arc.name])
    summary_ws.append(["Description", arc.description or ""])
    summary_ws.append(["Category", arc.category or ""])
    summary_ws.append(["Stages", len(arc.bom)])
    summary_ws.append(["Materials", material_count_total(arc.bom)])
    summary_ws.append(["Unlinked materials", unlinked_count_total(arc.bom)])
    flat = flatten_roots(arc.bom)
    summary_ws.append(["Total mass (kg)", total_mass_kg(flat)])

    # Timeline sheet — only written when at least one material has evolution,
    # so static BOMs stay single-sheet-simple.
    if has_evolution(arc.bom):
        years = list(range(2025, 2051, 5))
        timeline = generate_archetype_timeline(arc, years)
        tl_ws = wb.create_sheet("Timeline")
        tl_ws.append(["Stage", "Material", "Unit", "Method", *[str(y) for y in years]])
        for row in timeline.rows:
            stage = row.path[0] if row.path else ""
            node = find_node_in_roots(arc.bom, row.node_id)
            method = (node.evolution.method if (node and node.evolution) else "fixed")
            tl_ws.append([
                stage,
                row.name,
                row.unit,
                method,
                *[row.quantities.get(y, 0.0) for y in years],
            ])
        tl_ws.append([])
        tl_ws.append(["Total mass (kg)", "", "", "", *[timeline.total_mass_by_year.get(y, 0.0) for y in years]])
    return wb


@router.get("/bom/archetypes/{arc_id}/export")
async def export_archetype(arc_id: str) -> Response:
    arc = _get_archetype(arc_id)
    wb = _build_export_workbook(arc)
    filename = _sanitize_filename(arc.name) + "_bom.xlsx"
    return excel_response(wb, filename, kind="data")


# ── Multi-archetype export ───────────────────────────────────────────────────


_MULTI_BOM_COLUMNS = ["archetype_name", *_BOM_COLUMNS]


def _build_multi_export_workbook(archetypes: list[Archetype]) -> Workbook:
    for a in archetypes:
        _assert_exportable(a)
    wb = Workbook()
    # Archetypes metadata
    meta_ws = wb.active
    meta_ws.title = "Archetypes"
    meta_ws.append(["archetype_name", "folder", "description"])
    for arc in archetypes:
        meta_ws.append([arc.name, arc.folder or "", arc.description or ""])

    # Combined BOM
    bom_ws = wb.create_sheet("BOM")
    bom_ws.append(_MULTI_BOM_COLUMNS)
    for arc in archetypes:
        per_arc_rows: list[list] = []
        for root in arc.bom:
            _walk_for_export(root, root.name, "", per_arc_rows, stage_scope=root.scope or "",
                             stage_basis=root.basis or "")
        for r in per_arc_rows:
            bom_ws.append([arc.name, *r])

    # Scaling Reference — reuse the template content.
    scaling = wb.create_sheet("Scaling Reference")
    scaling.append(["Cohort Key", "Archetype", "Scaling Factor", "Notes"])
    scaling.append(["Usage", "Apply these factors when mapping cohorts to an archetype."])
    scaling.append(["Formula", "demand = count × scaling_factor × material_quantity"])

    # Instructions
    ins = wb.create_sheet("Instructions")
    ins.append(["Column", "Notes"])
    ins.append(["archetype_name (Archetypes sheet)", "Unique within the file. Referenced by every row in the BOM sheet."])
    ins.append(["folder (Archetypes sheet)", "Forward-slash path (e.g. 'Group_1/Type_A'). Empty = root. Max depth 5."])
    ins.append(["description (Archetypes sheet)", "Optional description."])
    ins.append(["archetype_name (BOM sheet)", "Points at an archetype in the Archetypes sheet."])
    ins.append(["Stage / Scope / Parent / Name / Type", "Same semantics as the single-archetype format. 'Scope' is 'inflows' | 'stock' | 'outflows' and is set ONLY on the stage root row (Parent empty). Empty = fall back to keyword matching."])
    ins.append(["Evolution Method", "One of 'fixed', 'learning_rate', 'rebound_effect', 'milestones'. Materials only."])
    ins.append(["Rebound Rate", "For 'rebound_effect': annual fractional *increase* in consumption (e.g. 0.02 = +2%/yr)."])
    ins.append(["Rebound Applies To Stages", "Optional for 'rebound_effect': ';'-separated stage names limiting where rebound is applied. Empty = all stages."])
    ins.append(["Milestone Years / Values", "Two ';'-separated parallel lists. Linear interpolation between."])

    return wb


_EI_DB = "ecoinvent-3.9.1-cutoff"


def _stage(arc: str, stage: str, scope: str, basis: str) -> dict:
    """A stage ROOT row. Scope and Basis ride on this row only."""
    return {"archetype_name": arc, "Stage": stage, "Scope": scope, "Basis": basis,
            "Name": stage, "Type": "component", "Quantity": 1, "Unit": "piece"}


def _mat(arc: str, stage: str, name: str, qty, unit: str, code: str = "", ei_name: str = "",
         ei_loc: str = "", **evolution) -> dict:
    """A material row under its stage root. A code links it to ecoinvent."""
    row = {"archetype_name": arc, "Stage": stage, "Parent": stage, "Name": name,
           "Type": "material", "Quantity": qty, "Unit": unit}
    if code:
        row.update({"Ecoinvent Database": _EI_DB, "Ecoinvent Code": code,
                    "Ecoinvent Name": ei_name, "Ecoinvent Location": ei_loc})
    row.update(evolution)
    return row


# Example rows of the downloadable template, keyed by COLUMN NAME. A row is
# written by header index (`_template_bom_row`), so adding, removing or
# reordering a column in `_BOM_COLUMNS` can never shift a value under the wrong
# header -- which is how Basis once pushed every cell one column left.
# Basis is set on stage root rows only: 'per unit' for a whole-life amount,
# 'per year' where the quantity is one year's amount (stock-phase consumption).
_TEMPLATE_BOM_EXAMPLES: list[dict] = [
    # Product_A -- full lifecycle with all four evolution methods illustrated.
    _stage("Product_A", "Manufacturing", "inflows", "per unit"),
    _mat("Product_A", "Manufacturing", "Steel", 900, "kg", "EXAMPLE_CODE_STEEL", "steel production", "GLO",
         **{"Evolution Method": "fixed"}),
    _mat("Product_A", "Manufacturing", "Aluminium", 120, "kg", "EXAMPLE_CODE_ALU", "aluminium production", "GLO",
         **{"Evolution Method": "learning_rate", "Learning Rate": -0.02, "Base Year": 2025}),
    _stage("Product_A", "Key Component", "inflows", "per unit"),
    _mat("Product_A", "Key Component", "Functional material", 300, "kg", "EXAMPLE_CODE_FUNCMAT",
         "functional material, generic", "GLO",
         **{"Evolution Method": "milestones", "Milestone Years": "2025;2035;2050", "Milestone Values": "300;230;180"}),
    _stage("Product_A", "Use Phase", "stock", "per year"),
    _mat("Product_A", "Use Phase", "Energy consumption", 2550, "kWh", "EXAMPLE_CODE_ELEC_MIX",
         "market for electricity, low voltage", "EU",
         **{"Evolution Method": "rebound_effect", "Rebound Rate": 0.015, "Base Year": 2025,
            "Rebound Applies To Stages": "Use Phase"}),
    _stage("Product_A", "End of Life", "outflows", "per unit"),
    _mat("Product_A", "End of Life", "Treatment, generic", 1, "piece"),

    # Product_B -- rebound with applies_to_stages filter + maintenance stage.
    _stage("Product_B", "Manufacturing", "inflows", "per unit"),
    _mat("Product_B", "Manufacturing", "Steel", 1100, "kg", "EXAMPLE_CODE_STEEL", "steel production", "GLO",
         **{"Evolution Method": "fixed"}),
    _stage("Product_B", "Use Phase", "stock", "per year"),
    _mat("Product_B", "Use Phase", "Fuel consumption", 727, "kg", "EXAMPLE_CODE_FUEL", "fuel, generic", "GLO",
         **{"Evolution Method": "rebound_effect", "Rebound Rate": 0.02, "Base Year": 2025,
            "Rebound Applies To Stages": "Use Phase"}),
    _stage("Product_B", "Maintenance", "stock", "per year"),
    _mat("Product_B", "Maintenance", "Replacement part", 13, "kg"),
    _stage("Product_B", "End of Life", "outflows", "per unit"),
    _mat("Product_B", "End of Life", "Treatment, generic", 1, "piece"),

    # Asset_C -- no stock-phase consumption (manufacture + EOL only).
    _stage("Asset_C", "Housing", "inflows", "per unit"),
    _mat("Asset_C", "Housing", "Steel enclosure", 250, "kg", "EXAMPLE_CODE_STEEL", "steel production", "GLO",
         **{"Evolution Method": "fixed"}),
    _stage("Asset_C", "Electronics", "inflows", "per unit"),
    _mat("Asset_C", "Electronics", "Power electronics", 60, "kg", "EXAMPLE_CODE_ELEC", "electronics, unspecified", "GLO",
         **{"Evolution Method": "learning_rate", "Learning Rate": -0.03, "Base Year": 2025}),
    _stage("Asset_C", "End of Life", "outflows", "per unit"),
    _mat("Asset_C", "End of Life", "Treatment, e-waste", 1, "piece"),
]


def _template_bom_row(example: dict) -> list:
    """Lay one example out under ``_MULTI_BOM_COLUMNS`` by header name.

    An unknown key raises, so a typo or a removed column fails loudly instead of
    being dropped; a column the example does not mention stays blank."""
    unknown = set(example) - set(_MULTI_BOM_COLUMNS)
    if unknown:
        raise KeyError(f"template example uses unknown BOM column(s): {sorted(unknown)}")
    return [example.get(col, "") for col in _MULTI_BOM_COLUMNS]


@router.get("/bom/template")
async def download_bom_template() -> Response:
    wb = Workbook()
    meta_ws = wb.active
    meta_ws.title = "Archetypes"
    meta_ws.append(["archetype_name", "folder", "description"])
    # Generic placeholders. MApper is domain-agnostic — examples cover three
    # archetypes with different stage shapes so users see the structure, not a
    # specific case study.
    meta_ws.append(["Product_A", "Group_1/Type_A", "Replace with your archetype (e.g. wind turbine, vehicle, building, device)."])
    meta_ws.append(["Product_B", "Group_1/Type_B", "A second archetype illustrating per-year stock-phase consumption."])
    meta_ws.append(["Asset_C", "Group_2/Type_C", "An archetype with no stock-phase consumption (manufacture + EOL only)."])

    bom_ws = wb.create_sheet("BOM")
    bom_ws.append(_MULTI_BOM_COLUMNS)
    for example in _TEMPLATE_BOM_EXAMPLES:
        bom_ws.append(_template_bom_row(example))

    instructions = wb.create_sheet("Instructions")
    instructions.append(["Column", "Notes"])
    instructions.append(["archetype_name (Archetypes sheet)", "Unique per file. Referenced by every row in the BOM sheet."])
    instructions.append(["folder (Archetypes sheet)", "Forward-slash path, e.g. 'Group_1/Type_A'. Empty = root. Max depth 5. Allowed characters: letters, digits, space, _, -"])
    instructions.append(["description (Archetypes sheet)", "Optional description."])
    instructions.append(["archetype_name (BOM sheet, first column)", "Points at an archetype defined in the Archetypes sheet."])
    instructions.append(["Stage", "Life cycle stage name. Examples: Manufacturing, Use Phase, Maintenance, End of Life. You can name them anything that fits your system. One row per unique Stage with empty Parent acts as that stage's root component."])
    instructions.append(["Basis", "What ONE ROW'S QUANTITY MEANS for the stage: 'per unit' (the whole-life amount for one functional unit) or 'per year' (one year's amount, multiplied by the years of life). Set ONLY on the stage root row. If empty the stage is UNDECLARED and computes at x1 -- it is never guessed from Scope. Scope is WHEN THE FLEET COUNTS IT; Basis is WHAT THE NUMBER MEANS."])
    instructions.append(["Pedigree Reliability / Completeness / Temporal / Geographical / Technological", "Monte Carlo uncertainty on THIS row's quantity: a data-quality score 1-5 per indicator (1 = best, and adds no uncertainty). Leave BLANK to leave the row unscored -- an unscored row contributes no foreground variance. Scores compose as sigma_i^2 = [ln(factor_i)/2]^2 using the same Weidema/Frischknecht factors ecoinvent applied to the background, so a foreground score and a background exchange are on one matrix."])
    instructions.append(["Basic Variance", "Underlying flow variance before any pedigree contribution (sigma_basic^2). Blank uses the default 0.0006. Only read when at least one pedigree score is set."])
    instructions.append(["", "NOTE: pedigree columns are IGNORED on a row whose Quantity is a parameter expression. Such a row inherits its uncertainty from the parameters it references -- score those in the Parameters tab instead. Carrying both would draw the shared driver twice and NARROW the reported spread."])
    instructions.append(["Scope", "Explicit DSM scope for the stage: 'inflows' (manufacturing / one-time), 'stock' (per-year use-phase / maintenance), 'outflows' (end-of-life). Set ONLY on the stage root row; child rows leave it blank. If empty, the system falls back to keyword-matching on the stage name."])
    instructions.append(["Parent", "Direct parent component name within the same Stage. Empty for stage roots."])
    instructions.append(["Name", "Node name."])
    instructions.append(["Description", "Optional free text for this row: a source, a modelling assumption. Informational only: it is kept, shown and exported again, and is not used in any calculation."])
    instructions.append(["Time Basis", "Fleet runs only: which year this row and its children resolve at. 'calendar' = the simulation year; 'vintage' = the year the unit was built. Applies to the row's evolution and global levers, and to parameters in its Quantity that have no basis of their own. Blank inherits from the parent row; with nothing set, Manufacturing and End of Life use vintage and Use Phase / Maintenance use calendar. The background database always follows the calendar year."])
    instructions.append(["Type", "'component' or 'material'. Materials are leaves and may link to ecoinvent. A 'unit' of an archetype is whatever your system tracks: a discrete item (vehicle, building, machine, device) or a continuous quantity (kg, kWh, m³)."])
    instructions.append(["Quantity / Unit", "Numeric quantity (e.g. 53.0) OR a parameter expression (e.g. material_mass * 0.35). Expressions resolve against the active ParameterSet at pipeline time. Operators: + - * / ** ( ). Functions: min, max, abs, round, sum. Use whatever unit fits the material (kg, kWh, m³, kg-CO₂eq, …)."])
    instructions.append(["Ecoinvent *", "Populate Database + Code for materials to link them. Name and Location are informational."])
    instructions.append(["Ecoinvent * (what can be linked)", "Link an ACTIVITY (a process). A row cannot link a biosphere flow (CO2, ammonia, ...): the import refuses the whole file and names the sheet, row and column. For a direct emission, create an authored activity (Database Explorer > New authored database) that carries the emission as a biosphere exchange, and link the row to that activity."])
    instructions.append(["Quantity sign for waste", "ecoinvent enters waste inputs with a NEGATIVE quantity: a waste-treatment activity has a negative production amount. A POSITIVE quantity on such an activity gives a credit, not a burden; the import warns but still imports. Enter waste-treatment rows with a negative quantity. A negative quantity on an ordinary activity is an avoided burden and is not flagged."])
    instructions.append(["Evolution Method", "One of 'fixed' (or blank), 'learning_rate', 'rebound_effect', 'milestones'. Materials only."])
    instructions.append(["Learning Rate / Base Year", "For 'learning_rate': Quantity(year) = Quantity × (1 + rate)^(year − base_year). Typically negative (efficiency gain)."])
    instructions.append(["Rebound Rate / Base Year", "For 'rebound_effect': annual fractional *increase* in consumption (e.g. 0.02 = +2%/yr). Typically positive. Mutually exclusive with Learning Rate and Milestones. Example: a product becomes more efficient (less consumption per unit of service) but users compensate by using it more, so net consumption grows ~2%/yr in the early transition years."])
    instructions.append(["Rebound Applies To Stages", "Optional filter for rebound_effect: semicolon-separated list of stage names (e.g. 'Use Phase' or 'Use Phase;Maintenance'). If empty, rebound applies regardless of stage."])
    instructions.append(["Milestone Years / Values", "For 'milestones': two ';'-separated parallel lists. Linear interpolation between."])

    scaling = wb.create_sheet("Scaling Reference")
    scaling.append(["Cohort Key", "Archetype", "Scaling Factor", "Notes"])
    scaling.append(["Product_A|Class_1", "Product_A", 1.00, "Base size"])
    scaling.append(["Product_A|Class_2", "Product_A", 1.25, "Mid size"])
    scaling.append(["Product_A|Class_3", "Product_A", 1.50, "Large size"])
    scaling.append([])
    scaling.append(["Usage", "Apply these factors when mapping cohorts to an archetype."])
    scaling.append(["Formula", "demand = count × scaling_factor × material_quantity"])
    scaling.append(["Cohort key format", "Pipe-delimited concatenation of your DSM dimension labels (e.g. 'Type_A|Class_1' if your system has 'type' and 'class' dimensions)."])

    return excel_response(wb, "mapper_archetypes_template.xlsx", kind="round_trip")


class BOMImportResult(BaseModel):
    id: str
    name: str
    stages: int
    materials: int
    linked: int
    unlinked: int
    warnings: list[str]


def _parse_bom_workbook(
    wb: Workbook,
    archetype_filter: str | None = None,
) -> tuple[list[BOMNode], list[str], list["BOMValidationRow"]]:
    """Parse the BOM sheet into stage-root BOMNode trees.

    Returns ``(roots, parse_warnings, validation_rows)``. The third element is
    a flat list of every material row's bw2 link context (db, code, name,
    location) tagged with its Excel row index — fed into ``validate_bom`` by
    the import endpoint. The validator runs once per workbook (Patch 2).

    If ``archetype_filter`` is set, only rows whose ``archetype_name`` column
    matches are included (for multi-archetype workbooks). The column is
    optional when ``archetype_filter`` is None (single-archetype format)."""
    if "BOM" not in wb.sheetnames:
        raise HTTPException(status_code=400, detail="Missing 'BOM' sheet in workbook.")
    ws = wb["BOM"]
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
    if not header_row:
        raise HTTPException(status_code=400, detail="BOM sheet is empty.")
    header = [str(c or "").strip() for c in header_row]
    required = {"Stage", "Parent", "Name", "Type", "Quantity", "Unit"}
    missing = required - set(header)
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"BOM sheet missing required columns: {sorted(missing)}",
        )
    idx = {col: header.index(col) for col in header}
    arc_col_idx: int | None = None
    for key in ("archetype_name", "Archetype", "Archetype Name"):
        if key in idx:
            arc_col_idx = idx[key]
            break

    def col(row: tuple, name: str, default=""):
        i = idx.get(name)
        if i is None or i >= len(row):
            return default
        v = row[i]
        return default if v is None else v

    warnings: list[str] = []
    validation_rows: list[BOMValidationRow] = []
    archetype_label = archetype_filter or ""
    # stage_name -> root BOMNode
    stages: dict[str, BOMNode] = {}
    # (stage, node_name) -> node map — parent lookup is scoped to its stage.
    # Assumes names are unique within a stage; duplicates trigger a warning.
    node_by_name: dict[tuple[str, str], BOMNode] = {}

    # Every row keeps its 1-based Excel sheet row (header = 1, first data row = 2)
    # from the moment it is read. Filtering and the roots-first sort below reorder
    # rows, so a position computed AFTER them is not the row the user sees in Excel:
    # every row number in a message, warning or refusal is this one.
    all_rows = list(enumerate(ws.iter_rows(min_row=2, values_only=True), start=2))
    if archetype_filter is not None and arc_col_idx is not None:
        rows = [
            (n, r) for n, r in all_rows
            if len(r) > arc_col_idx and r[arc_col_idx] is not None
            and str(r[arc_col_idx]).strip() == archetype_filter
        ]
    else:
        rows = all_rows
    # Process stage roots (empty Parent) first so children resolve.
    rows.sort(key=lambda nr: 0 if not str(col(nr[1], "Parent") or "").strip() else 1)

    def _ensure_stage_root(
        stage_name: str,
        explicit_scope: str | None = None,
        explicit_basis: str | None = None,
    ) -> BOMNode:
        if stage_name in stages:
            root = stages[stage_name]
            # Late-arriving explicit scope from a root row processed out of order
            # upgrades the placeholder's scope and is_annual.
            if explicit_scope and not root.scope:
                root.scope = explicit_scope
                root.is_annual = explicit_scope == "stock"
            # A Basis cell on any row of the stage declares it; first one wins.
            if explicit_basis and root.basis is None:
                root.basis = explicit_basis
            return root
        resolved = stage_to_scope(stage_name, explicit_scope)
        stage_root = BOMNode(
            name=stage_name, node_type="component", quantity=1, unit="piece",
            scope=explicit_scope or None,
            # `is_annual` is the scope-derived SUGGESTION only. `basis` is the
            # declaration, and it is left None unless the sheet says otherwise
            # -- an undeclared stage computes at x1 rather than being guessed.
            is_annual=(resolved == "stock"),
            basis=explicit_basis,
            children=[],
        )
        stages[stage_name] = stage_root
        node_by_name[(stage_name, stage_name)] = stage_root
        return stage_root

    for r_idx, row in rows:
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        stage = str(col(row, "Stage") or "").strip()
        parent_name = str(col(row, "Parent") or "").strip()
        name = str(col(row, "Name") or "").strip()
        scope_cell = str(col(row, "Scope") or "").strip().lower()
        explicit_scope: str | None = None
        if scope_cell:
            if scope_cell in ("inflows", "stock", "outflows"):
                explicit_scope = scope_cell
            else:
                warnings.append(
                    f"Row {r_idx}: invalid Scope '{scope_cell}'; must be inflows|stock|outflows. Ignored."
                )
        # Basis: what one row's quantity MEANS (see scope-vs-basis in CLAUDE.md).
        # Blank leaves the stage undeclared, which computes at x1 -- never
        # guessed from Scope.
        basis_cell = str(col(row, "Basis") or "").strip().lower().replace(" ", "_").replace("-", "_")
        explicit_basis: str | None = None
        if basis_cell:
            if basis_cell in ("per_unit", "per_year"):
                explicit_basis = basis_cell
                # ACCEPTED, APPLIED, FLAGGED. The reader is deliberately
                # tolerant -- `_ensure_stage_root` takes the first Basis cell
                # found anywhere in the stage -- because tightening it would
                # break workbooks already in the wild. Tolerant reader, strict
                # writer.
                #
                # But a generator that writes Basis on child rows contradicts
                # this file's own Instructions sheet ("Set ONLY on the stage
                # root row"), and it works only by accident: the moment two
                # children of one stage disagree, first-read silently wins and
                # the loser is invisible. Warn so the author can fix the
                # WRITER, without refusing a file that already exists.
                if parent_name:
                    warnings.append(
                        f"Row {r_idx}: Basis '{basis_cell}' is on a child row "
                        f"(parent '{parent_name}'), not the '{stage}' stage "
                        "root. Accepted and applied to the stage, but the first "
                        "Basis cell in a stage wins -- if two child rows "
                        "disagree, one is silently ignored. Set Basis on the "
                        "stage root row."
                    )
            else:
                warnings.append(
                    f"Row {r_idx}: invalid Basis '{basis_cell}'; must be "
                    f"'per unit' or 'per year'. Left undeclared."
                )
        node_type = str(col(row, "Type") or "").strip().lower() or "component"
        raw_qty = col(row, "Quantity", 1)
        qty: float = 1.0
        qty_expr: str | None = None
        if raw_qty is None or (isinstance(raw_qty, str) and not raw_qty.strip()):
            qty = 1.0
        elif isinstance(raw_qty, (int, float)) and not isinstance(raw_qty, bool):
            qty = float(raw_qty)
        else:
            # String cell: try numeric first (Excel sometimes stores numbers
            # as text), then treat as a parameter expression.
            s = str(raw_qty).strip()
            try:
                qty = float(s)
            except ValueError:
                qty_expr = s
                # Leave ``qty`` at 1.0 as a safe pre-resolution placeholder; the
                # pipeline will re-resolve against the active ParameterSet.
                # If the expression is a plain parameter name and no set is
                # active at import time, we still get 1.0 here — documented
                # behaviour: the editor shows "1 (unresolved)" until a set is
                # picked.
                warnings.append(
                    f"Row {r_idx}: Quantity '{s}' stored as expression; resolved at pipeline time."
                )
        unit = str(col(row, "Unit") or "unit").strip() or "unit"

        if not stage or not name:
            warnings.append(f"Row {r_idx}: missing Stage or Name; skipped.")
            continue
        if node_type not in ("component", "material"):
            warnings.append(f"Row {r_idx}: unknown Type '{node_type}'; defaulted to 'component'.")
            node_type = "component"

        link: EcoinventLink | None = None
        evolution: MaterialEvolution | None = None
        if node_type == "material":
            db = str(col(row, "Ecoinvent Database") or "").strip()
            code = str(col(row, "Ecoinvent Code") or "").strip()
            ec_name = str(col(row, "Ecoinvent Name") or "").strip()
            ec_loc = str(col(row, "Ecoinvent Location") or "").strip()
            if db and code:
                link = EcoinventLink(
                    database=db,
                    code=code,
                    name=ec_name,
                    location=ec_loc,
                )
            # Always emit a validation row for materials — even if one of
            # (db, code) is empty, the validator distinguishes "abstract row"
            # (both blank) from "structural error" (one set, one blank).
            if db or code:
                validation_rows.append(BOMValidationRow(
                    archetype=archetype_label,
                    stage=stage,
                    row_idx=r_idx,
                    name=name,
                    database=db or None,
                    code=code or None,
                    ecoinvent_name=ec_name,
                    ecoinvent_location=ec_loc,
                    unit=unit,
                    quantity=qty,
                    quantity_is_expression=qty_expr is not None,
                    # Stage roots are processed first (the sort above), so the
                    # root exists by the time any of its material rows is read.
                    stage_scope=(stages[stage].scope if stage in stages else None),
                ))

            ev_method = str(col(row, "Evolution Method") or "").strip().lower()
            if ev_method == "learning_rate":
                try:
                    lr = float(col(row, "Learning Rate", 0) or 0)
                except (TypeError, ValueError):
                    lr = 0.0
                    warnings.append(f"Row {r_idx}: invalid Learning Rate; defaulted to 0.")
                try:
                    base_year = int(float(col(row, "Base Year", 2025) or 2025))
                except (TypeError, ValueError):
                    base_year = 2025
                evolution = MaterialEvolution(
                    method="learning_rate", learning_rate=lr, base_year=base_year
                )
            elif ev_method == "rebound_effect":
                try:
                    rb = float(col(row, "Rebound Rate", 0) or 0)
                except (TypeError, ValueError):
                    rb = 0.0
                    warnings.append(f"Row {r_idx}: invalid Rebound Rate; defaulted to 0.")
                try:
                    base_year = int(float(col(row, "Base Year", 2025) or 2025))
                except (TypeError, ValueError):
                    base_year = 2025
                stages_cell = str(col(row, "Rebound Applies To Stages") or "").strip()
                applies_to: list[str] | None = None
                if stages_cell:
                    parts = [t.strip() for t in stages_cell.replace(",", ";").split(";")]
                    parts = [p for p in parts if p]
                    applies_to = parts or None
                evolution = MaterialEvolution(
                    method="rebound_effect",
                    rebound_rate=rb,
                    base_year=base_year,
                    applies_to_stages=applies_to,
                )
            elif ev_method == "milestones":
                ms = _parse_milestones(
                    str(col(row, "Milestone Years") or ""),
                    str(col(row, "Milestone Values") or ""),
                )
                if len(ms) >= 2:
                    evolution = MaterialEvolution(method="milestones", milestones=ms)
                else:
                    warnings.append(f"Row {r_idx}: milestones need ≥2 year/value pairs; ignored.")
            elif ev_method and ev_method != "fixed":
                warnings.append(f"Row {r_idx}: unknown Evolution Method '{ev_method}'; ignored.")

        # ── Pedigree (Monte Carlo uncertainty on this row's quantity) ──────
        # Six score columns plus a basic variance. Blank columns leave the row
        # UNSCORED, which contributes no foreground variance -- an added column
        # must never turn an unscored row into a scored one.
        #
        # The rule from the Monte Carlo patch is enforced HERE too, at the bulk
        # route: an EXPRESSION row may not carry its own uncertainty. It
        # inherits from the parameters in its expression; carrying its own as
        # well would draw the shared driver twice. The engine already rejects
        # it at compute time with a 400, but a workbook that silently imported
        # the scores would leave the user with a file whose whole point failed
        # only when they pressed Run.
        ped_scores: dict[str, int] = {}
        for col_name, indicator in _PEDIGREE_COLUMNS.items():
            # NOT `col(...) or ""` -- a literal 0 is falsy, so that idiom reads
            # an out-of-range 0 as a blank cell and drops it silently instead
            # of warning. The column is numeric; the text columns above can use
            # the shorter form because "" and None mean the same thing there.
            raw = str(col(row, col_name, "")).strip()
            if not raw:
                continue
            try:
                score = int(float(raw))
            except ValueError:
                warnings.append(
                    f"Row {r_idx}: '{col_name}' must be an integer 1-5, got {raw!r}. Ignored."
                )
                continue
            if not 1 <= score <= 5:
                warnings.append(
                    f"Row {r_idx}: '{col_name}' must be 1-5, got {score}. Ignored."
                )
                continue
            # Score 1 adds nothing, so recording it would only make an unscored
            # row look scored.
            if score > 1:
                ped_scores[indicator] = score

        uncertainty = None
        if ped_scores:
            if qty_expr:
                warnings.append(
                    f"Row {r_idx} ('{name}'): pedigree columns ignored — the quantity is an "
                    "expression, so its uncertainty comes from the parameters it references. "
                    "Score those instead."
                )
            else:
                basic_raw = str(col(row, "Basic Variance", "")).strip()
                kwargs: dict = {"pedigree": ped_scores}
                if basic_raw:
                    try:
                        kwargs["basic_variance"] = float(basic_raw)
                    except ValueError:
                        warnings.append(
                            f"Row {r_idx}: 'Basic Variance' must be a number, got {basic_raw!r}. "
                            "Using the default."
                        )
                uncertainty = RowUncertainty(**kwargs)

        # Optional and free-text: a blank cell (or an older workbook with no
        # Description column at all) imports as no description, unchanged.
        row_description = str(col(row, "Description") or "").strip() or None
        # Fleet time basis. Blank (or no column: an older workbook) inherits.
        tb_cell = str(col(row, "Time Basis") or "").strip().lower()
        row_time_basis: str | None = None
        if tb_cell in ("calendar", "vintage"):
            row_time_basis = tb_cell
        elif tb_cell and tb_cell != "inherit":
            warnings.append(
                f"Row {r_idx}: invalid Time Basis '{tb_cell}'; must be calendar, "
                f"vintage or blank (inherit). Ignored."
            )

        node = BOMNode(
            name=name,
            node_type=node_type,
            quantity=qty,
            quantity_expression=qty_expr,
            unit=unit,
            children=[] if node_type == "component" else None,
            ecoinvent_activity=link,
            evolution=evolution,
            uncertainty=uncertainty,
            description=row_description,
            time_basis=row_time_basis,
        )

        if not parent_name:
            # Stage root row. If Name == Stage, this row IS the stage root;
            # otherwise make a stage root and attach as top-level child.
            if name == stage and stage not in stages:
                node.scope = explicit_scope or None
                # `basis` must be assigned HERE too. This row BECOMES the stage
                # root, so `_ensure_stage_root` -- the only other place that
                # carries basis onto a root -- is never reached for it. Without
                # this line the Basis column was inert on every real workbook:
                # scope landed, basis was silently dropped, and a declared
                # `per year` computed at x1 exactly like an undeclared stage.
                node.basis = explicit_basis
                node.is_annual = stage_to_scope(stage, explicit_scope) == "stock"
                stages[stage] = node
                node_by_name[(stage, stage)] = node
                continue
            parent = _ensure_stage_root(stage, explicit_scope, explicit_basis)
            parent.children = parent.children or []
            parent.children.append(node)
            node_by_name[(stage, name)] = node
            continue

        # Non-root row: find parent by (stage, parent_name).
        if stage not in stages:
            _ensure_stage_root(stage, explicit_scope, explicit_basis)
            warnings.append(
                f"Row {r_idx}: stage '{stage}' was not defined explicitly; created a default stage root."
            )
        elif explicit_basis and stages[stage].basis is None:
            # The stage root already exists (an explicit root row created it),
            # so `_ensure_stage_root` -- which carries basis and documents
            # "first one wins" -- is never reached. Without this the tolerance
            # was real only for IMPLICITLY created roots, and a workbook that
            # puts Basis on child rows under an explicit root silently lost it.
            # `is None` keeps first-read-wins: an explicit root row's value,
            # and the first child's among children.
            stages[stage].basis = explicit_basis

        parent = node_by_name.get((stage, parent_name))
        if parent is None:
            warnings.append(
                f"Row {r_idx}: parent '{parent_name}' not found in stage '{stage}'; attached to stage root instead."
            )
            parent = stages[stage]
        if parent.node_type == "material":
            parent.node_type = "component"
            parent.ecoinvent_activity = None
        parent.children = parent.children or []
        parent.children.append(node)
        if (stage, name) in node_by_name:
            warnings.append(
                f"Row {r_idx}: duplicate node name '{name}' in stage '{stage}'; later rows cannot reference it unambiguously."
            )
        node_by_name[(stage, name)] = node

    roots = list(stages.values())
    assign_ids_to_roots(roots)
    return roots, warnings, validation_rows


class MultiImportArchetypeSummary(BaseModel):
    id: str
    name: str
    folder: str | None
    stages: int
    materials: int
    linked: int
    unlinked: int
    action: str = "created"  # "created" | "updated"
    # Patch 2: counts surfaced in the post-upload UI banner.
    validation_error_rows: int = 0
    validation_warning_rows: int = 0


class MultiImportResult(BaseModel):
    format: str  # "single" | "multi"
    mode: str = "merge"  # "merge" | "replace"
    created: int
    updated: int = 0
    folders_created: int
    archetypes: list[MultiImportArchetypeSummary]
    warnings: list[str]
    # Patch 2: per-archetype validation reports keyed by archetype id. The UI
    # renders these in the post-upload modal; the union of all errors here is
    # what blocks LCA compute.
    validation_reports: dict[str, ValidationReport] = {}


def _read_archetypes_sheet(wb: Workbook) -> list[dict]:
    """Parse the Archetypes sheet into a list of dicts with keys:
    archetype_name, folder, description. Raises HTTPException on malformed."""
    ws = wb["Archetypes"]
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
    if not header_row:
        raise HTTPException(status_code=400, detail="Archetypes sheet is empty.")
    header = [str(c or "").strip() for c in header_row]
    if "archetype_name" not in header:
        raise HTTPException(status_code=400, detail="Archetypes sheet missing 'archetype_name' column.")
    idx = {c: header.index(c) for c in header}

    def pick(row: tuple, key: str) -> str:
        i = idx.get(key)
        if i is None or i >= len(row) or row[i] is None:
            return ""
        return str(row[i]).strip()

    out: list[dict] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or all(v is None or str(v).strip() == "" for v in row):
            continue
        name = pick(row, "archetype_name")
        if not name:
            continue
        out.append({
            "name": name,
            "folder": pick(row, "folder") or None,
            "description": pick(row, "description") or None,
        })
    return out


def _apply_validation_to_archetype(arc: Archetype, report: ValidationReport) -> None:
    """Stamp ``validation_status`` / ``validation_message`` onto every material
    node in ``arc.bom`` based on the report, and attach the report to ``arc``.

    Mutates ``arc`` in place. Resets all material nodes to ``"ok"`` first so
    re-imports clear stale status from a previous validation."""
    by_node = issues_by_node_key(report)
    for node in iter_all_materials(arc.bom):
        # Clear any stale status from a prior import.
        node.validation_status = "ok"
        node.validation_message = None
        # The validator keys on (archetype, stage, name); the stage here is
        # the root BOMNode's name. We need the path from root to material.
        # Find the matching archetype root by walking the tree:
    # Build (stage, name) → node lookup once per archetype.
    node_lookup: dict[tuple[str, str], BOMNode] = {}
    for stage_root in arc.bom:
        for child in iter_all_materials([stage_root]):
            node_lookup[(stage_root.name, child.name)] = child
    for (arc_name, stage, name), bucket in by_node.items():
        if arc_name and arc_name != arc.name:
            continue
        node = node_lookup.get((stage, name))
        if node is None:
            continue
        # Pick the worst severity for this row's status.
        has_error = any(i.severity == "error" for i in bucket)
        node.validation_status = "error" if has_error else "warning"
        node.validation_message = "; ".join(i.message for i in bucket)
    arc.validation_report = report


def _archetype_reference_sites(project: str) -> dict[str, list[str]]:
    """archetype_id -> human-readable places that reference it.

    THREE surfaces, and they are the complete set. `DependencyRule
    .dependent_archetype_id` looks like a fourth and is not: it holds a dependent
    COHORT KEY (`"Fuel Station|Large"`), a different namespace — checked against
    live data, 0 of 6 resolve as BOM archetype ids while all 21
    `SubsystemCohortMapping.archetype_id` do.

    Best-effort: a store that cannot be read contributes nothing rather than
    failing the import. This feeds a WARNING, never a refusal.
    """
    sites: dict[str, list[str]] = {}

    def _add(arc_id: str | None, where: str) -> None:
        if arc_id:
            sites.setdefault(arc_id, []).append(where)

    # 1. system-level cohort mappings
    try:
        from mapper.api.dsm import _proj_systems

        systems = _proj_systems(project)
        for sys_id, cm in _proj_cohort_mappings(project).items():
            label = getattr(systems.get(sys_id), "name", None) or sys_id
            for row in cm.mappings or []:
                _add(getattr(row, "archetype_id", None), f"cohort mapping of '{label}'")
    except Exception:  # pragma: no cover — best effort
        pass

    # 2. subsystem cohort mappings
    try:
        from mapper.api.subsystems import _proj_subs

        for _sys_id, subs in _proj_subs(project).items():
            for sub in subs.values():
                for scm in (sub.cohort_mappings or {}).values():
                    _add(
                        getattr(scm, "archetype_id", None),
                        f"subsystem '{sub.name}' cohort mapping",
                    )
    except Exception:  # pragma: no cover — best effort
        pass

    # 3. archetype composition
    try:
        for arc in _proj_archetypes(project).values():
            for inc in arc.includes or []:
                _add(
                    getattr(inc, "archetype_id", None),
                    f"composition of archetype '{arc.name}'",
                )
    except Exception:  # pragma: no cover — best effort
        pass

    return sites


@router.post(
    "/bom/archetypes/import",
    response_model=MultiImportResult,
    dependencies=[Depends(verify_project_state)],
)
async def import_archetype(
    file: UploadFile = File(...),
    mode: str = Query("merge", pattern="^(merge|replace)$"),
) -> MultiImportResult:
    try:
        data = await file.read()
        wb = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read workbook: {e}")

    project = _current_project()
    warnings: list[str] = []
    touched: list[tuple[Archetype, str]] = []  # (archetype, "created" | "updated")

    # ── Validate the workbook BEFORE destroying anything ──────────────────
    #
    # Replace used to clear the library and THEN parse. A well-formed workbook
    # whose Archetypes sheet had zero rows wiped every archetype and answered
    # 400 -- reproduced: 3 archetypes in, 0 out, "Archetypes sheet has no
    # rows.". Same class as the empty-upload guard: an operation that destroys
    # working state as a side effect of doing what was asked.
    #
    # Both branches could 400 after the wipe -- the multi format on an empty
    # sheet or a duplicate name, the legacy one on a malformed BOM sheet -- so
    # both are parsed here and REUSED below rather than re-parsed. This is the
    # preview-then-apply shape the two subsystem import routes already use.
    pre_meta: list[dict] | None = None
    pre_single: tuple | None = None
    if "Archetypes" in wb.sheetnames:
        pre_meta = _read_archetypes_sheet(wb)
        if not pre_meta:
            raise HTTPException(status_code=400, detail="Archetypes sheet has no rows.")
        _seen: set[str] = set()
        for _m in pre_meta:
            if _m["name"] in _seen:
                raise HTTPException(
                    status_code=400,
                    detail=f"Duplicate archetype_name '{_m['name']}' in Archetypes sheet.",
                )
            _seen.add(_m["name"])
    else:
        pre_single = _parse_bom_workbook(wb)

    # ── A BOM row cannot link a biosphere flow: refuse BEFORE anything is written ──
    # Parsed once here (the multi format reuses these results in the loop below). Only
    # this one class refuses the whole file: every other link problem is reported per
    # row and the archetype still imports, but a biosphere link can never compute, and
    # saying so at the door beats a 500 at the first Calculate.
    pre_multi: dict[str, tuple] = {}
    if pre_meta is not None:
        for _m in pre_meta:
            pre_multi[_m["name"]] = _parse_bom_workbook(wb, archetype_filter=_m["name"])
        _bio_rows = [r for _p in pre_multi.values() for r in find_biosphere_link_rows(_p[2])]
    else:
        assert pre_single is not None
        _bio_rows = find_biosphere_link_rows(pre_single[2])
    if _bio_rows:
        from mapper.core.bom_validator import biosphere_link_message

        raise HTTPException(status_code=422, detail={
            "error": "bom_biosphere_link",
            "message": (
                f"{len(_bio_rows)} row(s) in the BOM sheet link a biosphere flow, so nothing was "
                "imported and your project is unchanged. " + BIOSPHERE_LINK_HELP
            ),
            "rows": [{
                "sheet": "BOM", "row": r.row_idx, "columns": ["Ecoinvent Database", "Ecoinvent Code"],
                "archetype": r.archetype, "stage": r.stage, "name": r.name,
                "database": r.database, "code": r.code,
                "message": biosphere_link_message(r.archetype, r.stage, r.name, r.row_idx, r.database or "", r.code or ""),
            } for r in _bio_rows],
        })

    # Snapshot the library BEFORE replace wipes it. Both modes then upsert by
    # NAME, so an archetype whose name is in the workbook keeps its id.
    #
    # Replace used to re-mint every id, and that is not what "replace" means.
    # The mode's actual job is DELETING archetypes absent from the workbook;
    # re-minting was a side effect of clearing the dict before building the name
    # index below — the old code captured `existing` and then used it only to
    # delete files. An archetype id is referenced from three places
    # (`_archetype_reference_sites`), so re-minting silently orphaned every one
    # of them. It has now done so twice to the same project.
    existing_by_id: dict[str, Archetype] = dict(_proj_archetypes(project))
    ref_sites = _archetype_reference_sites(project)

    if mode == "replace":
        with _lock:
            _proj_archetypes(project).clear()
        for arc_id in existing_by_id:
            try:
                _forget_archetype(project, arc_id)
            except Exception:  # pragma: no cover — filesystem best-effort
                pass

    # name → existing archetype, for BOTH modes.
    name_to_existing: dict[str, Archetype] = {a.name: a for a in existing_by_id.values()}

    def _upsert(
        name: str,
        description: str | None,
        category: str | None,
        folder: str | None,
        roots: list,
    ) -> tuple[Archetype, str]:
        existing = name_to_existing.get(name)
        if existing is not None and existing.id:
            arc = Archetype(
                id=existing.id,
                name=name,
                description=description if description is not None else existing.description,
                category=category if category is not None else existing.category,
                folder=folder if folder is not None else existing.folder,
                bom=roots,
                created_at=existing.created_at or _now_iso(),
                updated_at=_now_iso(),
                # The BOM workbook cannot express a composition reference — the
                # exporter REFUSES to write a composed archetype — so a blank
                # `includes` in the file means "not expressible here", never
                # "the user removed it". Dropping it (which both modes did)
                # destroyed composition on every import, and composition is the
                # one reference surface with no manual repair path.
                includes=existing.includes,
            )
            action = "updated"
        else:
            arc = Archetype(
                id=str(uuid.uuid4()),
                name=name,
                description=description,
                category=category,
                folder=folder,
                bom=roots,
                created_at=_now_iso(),
                updated_at=_now_iso(),
            )
            action = "created"
        with _lock:
            _proj_archetypes(project)[arc.id] = arc  # type: ignore[index]
        _persist_archetype(project, arc)
        return arc, action

    # Per-archetype validation rows accumulated across the workbook so we can
    # run the bw2 validator once at the end (cheap-first ordering relies on the
    # per-(db,code) cache surviving across archetypes — the same upstream
    # activity is referenced by many archetypes' BOMs).
    arc_to_validation_rows: dict[str, list[BOMValidationRow]] = {}

    if "Archetypes" in wb.sheetnames:
        # ── Multi-archetype format ──
        # Parsed and validated above, before the wipe. Reused, not re-parsed.
        meta = pre_meta or []

        for m in meta:
            roots, wrn, vrows = pre_multi[m["name"]]   # parsed once, in the pre-flight above
            if not roots:
                warnings.append(f"Archetype '{m['name']}': no BOM rows found; skipped.")
                continue
            for w in wrn:
                warnings.append(f"[{m['name']}] {w}")
            folder = _normalize_folder(m["folder"])
            arc, action = _upsert(m["name"], m["description"], None, folder, roots)
            touched.append((arc, action))
            arc_to_validation_rows[arc.id or ""] = vrows
        fmt = "multi"
    else:
        # ── Legacy single-archetype format (Summary sheet optional). ──
        # Parsed above, before the wipe. Reused, not re-parsed.
        assert pre_single is not None
        roots, warnings, single_vrows = pre_single
        name = file.filename.rsplit(".", 1)[0] if file.filename else "Imported archetype"
        description: str | None = None
        category: str | None = None
        if "Summary" in wb.sheetnames:
            sws = wb["Summary"]
            for row in sws.iter_rows(min_row=2, values_only=True):
                if not row or row[0] is None:
                    continue
                key = str(row[0]).strip().lower()
                val = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
                if key == "name" and val:
                    name = val
                elif key == "description":
                    description = val or None
                elif key == "category":
                    category = val or None
        arc, action = _upsert(name, description, category, None, roots)
        touched.append((arc, action))
        # Re-tag rows with the resolved archetype name (parser used "" since
        # there's no archetype_name column in single-archetype workbooks).
        for vr in single_vrows:
            vr.archetype = arc.name
        arc_to_validation_rows[arc.id or ""] = single_vrows
        fmt = "single"

    # ── Validate every imported archetype against bw2data (Patch 2) ──────
    # One pass per archetype keeps the per-row error messages accurate; the
    # bw2 result cache lives inside each call but is cheap to rebuild.
    for arc, _action in touched:
        vrows = arc_to_validation_rows.get(arc.id or "", [])
        report = validate_bom(vrows, project_name=project) if vrows else ValidationReport(
            total_rows=0, valid_rows=0, error_rows=0, warning_rows=0,
            project_name=project,
        )
        _apply_validation_to_archetype(arc, report)
        # Persist the updated archetype JSON (now with per-row status + report).
        _persist_archetype(project, arc)

    # Auto-register any folders that were introduced.
    existing_folders = set(dsm_storage.load_folders(project))
    new_folders: set[str] = set()
    for arc, _ in touched:
        if arc.folder and arc.folder not in existing_folders:
            new_folders.add(arc.folder)
            parts = arc.folder.split("/")
            for i in range(1, len(parts)):
                new_folders.add("/".join(parts[:i]))
    if new_folders:
        dsm_storage.save_folders(project, sorted(existing_folders | new_folders))

    summaries: list[MultiImportArchetypeSummary] = []
    validation_reports: dict[str, ValidationReport] = {}
    created_count = 0
    updated_count = 0
    for arc, action in touched:
        mats = material_count_total(arc.bom)
        unlinked = unlinked_count_total(arc.bom)
        report = arc.validation_report
        err_rows = report.error_rows if report else 0
        warn_rows = report.warning_rows if report else 0
        summaries.append(MultiImportArchetypeSummary(
            id=arc.id or "",
            name=arc.name,
            folder=arc.folder,
            stages=len(arc.bom),
            materials=mats,
            linked=mats - unlinked,
            unlinked=unlinked,
            action=action,
            validation_error_rows=err_rows,
            validation_warning_rows=warn_rows,
        ))
        if report and arc.id:
            validation_reports[arc.id] = report
        if action == "updated":
            updated_count += 1
        else:
            created_count += 1

    # (The import's own cache eviction moved into `_persist_archetype`, which
    # every write goes through — one mechanism, not two.)

    # An archetype whose NAME is absent from the workbook is deleted by replace
    # mode. That is the mode's job and it is not refused — a rename-and-replace
    # is legitimate. But it is the one case ids cannot survive, so anything that
    # referenced it is now orphaned, and saying nothing is how this went
    # unnoticed twice. Warn, naming the archetype and every place that pointed
    # at it.
    if mode == "replace":
        imported_names = {a.name for a, _ in touched}
        for arc_id, old_arc in existing_by_id.items():
            if old_arc.name in imported_names:
                continue  # survived by name → id preserved → references intact
            where = ref_sites.get(arc_id) or []
            if where:
                warnings.append(
                    f"'{old_arc.name}' is not in this workbook, so it was deleted. "
                    f"{len(where)} reference(s) to it are now unresolved: "
                    + "; ".join(sorted(set(where))[:5])
                    + (" …" if len(set(where)) > 5 else "")
                    + ". Re-import with that archetype present, or repoint those "
                    "references."
                )

    return MultiImportResult(
        format=fmt,
        mode=mode,
        created=created_count,
        updated=updated_count,
        folders_created=len(new_folders),
        archetypes=summaries,
        warnings=warnings,
        validation_reports=validation_reports,
    )
