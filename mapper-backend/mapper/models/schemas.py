# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from mapper.models.authored_schemas import AuthoredUncertainty, CoverageGap
from mapper.models.limit_schemas import KnownLimit
from mapper.models.link_schemas import LinkTranslationSummary


# ── Phase 0 ──────────────────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str
    brightway2_version: str
    current_project: str


class ProjectResponse(BaseModel):
    name: str
    is_current: bool


class SwitchProjectRequest(BaseModel):
    name: str


class CreateProjectRequest(BaseModel):
    name: str


class DuplicateProjectRequest(BaseModel):
    source_name: str
    new_name: str


class RenameProjectRequest(BaseModel):
    name: str
    new_name: str


class ExportProjectRequest(BaseModel):
    name: str
    # "modelling" is the DEFAULT: a full export bundles licensed ecoinvent
    # content the recipient is not entitled to, and buffering a 38 GB project
    # wedges the backend. "full" is opt-in and marked as licensed.
    mode: Literal["modelling", "full"] = "modelling"


class DeleteProjectResponse(BaseModel):
    deleted: bool
    current_project: str


class DatabaseResponse(BaseModel):
    name: str
    records: int
    modified: str | None
    is_prospective: bool = False
    prospective_meta: dict | None = None


# ── Phase 1A: Activities ──────────────────────────────────────────────────────

class ActivitySummary(BaseModel):
    key: str           # string repr of bw2 tuple key, e.g. "('db', 'abc')"
    code: str
    name: str
    location: str
    unit: str
    product: str
    database: str
    # Biosphere flows only: the compartment, e.g. ["air", "urban air close to
    # ground"]. Empty for technosphere activities.
    categories: list[str] = []


class ActivityPage(BaseModel):
    items: list[ActivitySummary]
    total: int
    offset: int
    limit: int


class ActivityDistinctValues(BaseModel):
    locations: list[str]
    units: list[str]


class ExchangeDetail(BaseModel):
    input_key: str
    input_name: str
    input_location: str
    input_categories: list[str] = []
    input_unit: str
    input_database: str
    amount: float
    type: str


class ActivityDetail(BaseModel):
    key: str
    code: str
    name: str
    location: str
    unit: str
    product: str
    database: str
    categories: list[str] = []
    exchanges: list[ExchangeDetail]
    metadata: dict


class ActivityExportDetail(BaseModel):
    database: str
    code: str
    name: str
    reference_product: str
    location: str
    unit: str
    classifications: str
    comment: str
    production_amount: float
    technosphere_count: int
    biosphere_count: int
    activity_type: str


class ActivityExportRequest(BaseModel):
    codes: list[str]


class ActivityExportSelectionRequest(BaseModel):
    codes: list[str]
    format: str = "xlsx"


class MethodIndicator(BaseModel):
    indicator: str
    tuple: list[str]


class MethodCategory(BaseModel):
    category: str
    indicators: list[MethodIndicator]


class MethodFamily(BaseModel):
    family: str
    categories: list[MethodCategory]


# ── Phase 1B: Ecoinvent Import ────────────────────────────────────────────────

class ValidateCredentialsRequest(BaseModel):
    username: str
    password: str


class ValidateCredentialsResponse(BaseModel):
    valid: bool
    versions: list[str]
    message: str


class ImportEcoinventRequest(BaseModel):
    username: str
    password: str
    version: str
    system_model: str
    #: The user explicitly chose "Replace existing database" for a name that is
    #: already in the project. Without it an existing name is refused (409).
    replace_existing: bool = False
    #: Folder for a project backup written before the old database is deleted
    #: (only with ``replace_existing``). None: no backup.
    backup_dir: str | None = None


class BrowseFolderRequest(BaseModel):
    path: str


class BrowseFolderResponse(BaseModel):
    valid: bool
    spold_count: int
    path: str
    message: str = ""


class ImportLocalEcoinventRequest(BaseModel):
    db_name: str
    dirpath: str
    #: The user explicitly chose "Replace existing database" for a name that is
    #: already in the project. Without it an existing name is refused (409).
    replace_existing: bool = False
    #: Folder for a project backup written before the old database is deleted
    #: (only with ``replace_existing``). None: no backup.
    backup_dir: str | None = None


class TaskStartedResponse(BaseModel):
    task_id: str
    status: str


class TaskProgressMessage(BaseModel):
    step: str
    progress: float
    message: str


# ── Phase 1C: LCA ─────────────────────────────────────────────────────────────

class FunctionalUnit(BaseModel):
    key: str
    amount: float


class LCACalculateRequest(BaseModel):
    functional_unit: FunctionalUnit
    method: list[str]


class LCAResult(BaseModel):
    task_id: str
    method: list[str]
    functional_unit_name: str
    functional_unit_amount: float
    score: float
    unit: str
    calculated_at: str


class ContributionItem(BaseModel):
    activity_name: str
    activity_key: str
    location: str
    amount: float
    unit: str
    percentage: float


class ContributionsResponse(BaseModel):
    items: list[ContributionItem]
    rest_amount: float
    rest_percentage: float


class SankeyNode(BaseModel):
    id: str
    name: str
    location: str


class SankeyLink(BaseModel):
    source: str
    target: str
    value: float


class SankeyData(BaseModel):
    nodes: list[SankeyNode]
    links: list[SankeyLink]
    # Total nodes the cycle-safe BFS discovered before applying the node-budget
    # cap. ``truncated`` is True when ``total_nodes_discovered > max_nodes`` and
    # the returned ``nodes``/``links`` have been pruned (best-first by edge
    # value from the root). The UI uses these to render a banner like
    # "Showing top N of M nodes by impact contribution."
    total_nodes_discovered: int = 0
    truncated: bool = False


# ── Multi-Activity LCA Calculator ──────────────────────────────────────────────


class ActivityDemandItem(BaseModel):
    database: str
    code: str
    amount: float = 1.0


class ActivityLCARequest(BaseModel):
    activities: list[ActivityDemandItem]
    methods: list[list[str]]
    #: Database to compute against, translated like every other route. None:
    #: each activity runs in its own database.
    compute_database: str | None = None


class ActivityContribution(BaseModel):
    name: str
    location: str
    database: str
    code: str
    demand_amount: float
    demand_unit: str
    impact: float
    percentage: float


class ActivityLCAMethodResult(BaseModel):
    method: list[str]
    method_label: str
    score: float
    unit: str
    contributions: list[ActivityContribution]


class ActivityLCAResult(BaseModel):
    results: list[ActivityLCAMethodResult]
    elapsed_seconds: float = 0.0
    #: Indicators this result cannot speak for: an activity in the demand is a
    #: PARTIAL authored one with no flow characterised by that method.
    coverage_gaps: list[CoverageGap] | None = None  # None = not recorded (pre-check result)
    #: Known limits of the methods and databases this run used
    #: (core/known_limits.py). None = not recorded (the result predates them).
    known_limits: list[KnownLimit] | None = None
    #: Authored exchanges this run used and where their uncertainty came from
    #: (``ecoinvent`` or ``supplied``). Empty when the run used none.
    authored_uncertainty: list[AuthoredUncertainty] = Field(default_factory=list)
    #: Compute-time provenance. ``None`` on results stored before this
    #: shipped -- a builder writes "not recorded", NEVER today's date.
    computed_at: str | None = None          # ISO-8601 UTC
    mapper_version: str | None = None
    #: Database the scores were computed against (None: each activity's own).
    compute_database: str | None = None
    #: Databases the linked activities really ran in. None = not recorded.
    databases_used: list[str] | None = None
    warnings: list[str] = Field(default_factory=list)
    #: How the activities were found in ``compute_database``
    #: (core/prospective_links.py). Empty when none had to be translated.
    link_translation: list[LinkTranslationSummary] = Field(default_factory=list)


# ── Archetype LCA Calculator ────────────────────────────────────────────────


class ArchetypeLCACalculateRequest(BaseModel):
    archetype_id: str
    scope: str = "all"  # "inflows" | "stock" | "outflows" | "all"
    amount: float = 1.0  # legacy fallback when stage_amounts is empty
    stage_amounts: dict[str, float] | None = None  # {"Manufacturing": 1, "Use Phase": 15, ...}
    methods: list[list[str]]
    # Optional prospective LCI database to compute against (e.g. premise-
    # generated `<base>_<iam>_<ssp>_<year>`). When None, runs against base
    # ecoinvent. Demand is re-keyed via `_translate_demand_to_database` —
    # activities not present in `compute_database` fall back to source DB
    # and surface warnings on the result.
    compute_database: str | None = None
    # Optional named parameter scenario from the active project's
    # ParameterTable. When set, BOM `quantity_expression` strings are
    # resolved against that scenario's overrides; when None, the table's
    # base values are used (matches today's behavior).
    parameter_scenario: str | None = None
    # {"per_unit": 1.0, "per_year": <lifetime>}. Consulted ONLY for nodes below
    # a stage root -- i.e. a spliced child archetype's stage, which carries its
    # own basis and must keep it. Absent → every material takes its stage
    # root's amount, byte-identical to pre-composition behaviour.
    basis_amounts: dict[str, float] | None = None


class MaterialContribution(BaseModel):
    name: str
    stage: str
    component: str
    quantity: float
    unit: str
    impact: float
    percentage: float


class ArchetypeLCAMethodResult(BaseModel):
    method: list[str]
    method_label: str
    score: float
    unit: str
    contributions: list[MaterialContribution]


class StageBreakdownEntry(BaseModel):
    """One method's per-stage subtotals, addressed by the FULL method tuple.

    The tuple is the identity; ``method[-1]`` is not unique across a method
    family and must never be used to look an entry up.
    """

    method: list[str]
    by_stage: dict[str, float] = {}


class ArchetypeLCACalculateResult(BaseModel):
    archetype_id: str
    archetype_name: str
    scope: str
    amount: float
    stage_amounts: dict[str, float] = {}
    stages_included: list[str]
    results: list[ArchetypeLCAMethodResult]
    elapsed_seconds: float = 0.0
    # Echoed back from the request — let callers tag results with the
    # prospective DB and parameter scenario they ran against (used by the
    # Impact Assessment Single-product mode to assemble multi-axis envelopes
    # client-side without round-tripping back to the request).
    compute_database: str | None = None
    #: Databases the linked activities really ran in. None = not recorded.
    databases_used: list[str] | None = None
    parameter_scenario: str | None = None
    #: Year the archetype's quantities were resolved at (learning rate,
    #: milestones, rebound, keyframed parameters). None = as entered.
    foreground_year: int | None = None
    #: Materials in scope whose quantity changes over time. None = not recorded:
    #: the result predates 0.5.6 and may have ignored them.
    evolving_materials: int | None = None
    # Non-fatal warnings from the database translation (e.g. a compute
    # database not in this project). Link fallbacks are in link_translation.
    warnings: list[str] = []
    #: How the links to the base were found in each prospective database
    #: (core/prospective_links.py). Empty when no prospective database is used.
    link_translation: list[LinkTranslationSummary] = Field(default_factory=list)
    #: Indicators this result cannot speak for: a PARTIAL authored activity it
    #: used has no flow characterised by that method, so its contribution is
    #: unknown, not zero. An annotation -- never changes a number.
    coverage_gaps: list[CoverageGap] | None = None  # None = not recorded (pre-check result)
    #: Known limits of the methods and databases this run used
    #: (core/known_limits.py). None = not recorded (the result predates them).
    known_limits: list[KnownLimit] | None = None
    #: Authored exchanges this run used and where their uncertainty came from
    #: (``ecoinvent`` or ``supplied``). Empty when the run used none.
    authored_uncertainty: list[AuthoredUncertainty] = Field(default_factory=list)
    # Per-method, per-stage subtotal of impact (Patch 4B). Populated only
    # when `scope == "all"` — for specific-stage scopes the result is
    # already that one stage and a breakdown would be redundant.
    # A LIST addressed by the full method tuple, never a dict keyed by the
    # indicator label: EF v3.1's 25 indicators share only 14 labels, and the
    # old `{method_label: ...}` shape silently dropped 11 of them (all four
    # climate-change variants collapsing onto whichever was written last).
    # Per-method invariant: sum of stage values equals method.score within
    # float epsilon.
    stage_breakdown: list[StageBreakdownEntry] | None = None
    #: Compute-time provenance. ``None`` on results stored before this
    #: shipped -- a builder writes "not recorded", NEVER today's date.
    computed_at: str | None = None          # ISO-8601 UTC
    mapper_version: str | None = None
    #: The per-basis multiplier the quantities were flattened with
    #: (``{"per_unit": 1.0, "per_year": <lifetime>}``). Load-bearing on the
    #: NUMBER -- a lifetime-15 run and a 1-year run differ 15x on the annual
    #: stages -- and its companion ``stage_amounts`` was already echoed while
    #: this was not, so a result could not say which multiplier produced it.
    basis_amounts: dict[str, float] | None = None
    #: The project convention in force at compute time. It decides whether the
    #: basis multiplier applies AT ALL (``life_cycle`` means the BOM already
    #: holds whole-life quantities), so the multipliers alone are ambiguous
    #: without it.
    use_phase_basis: str | None = None
    #: Content hashes of what produced this result, at COMPUTE time.
    #: ``{archetype_id: "bom:v1:<hex>"}`` and ``"param:v1:<hex>"``. Two, not
    #: one, so a change is ATTRIBUTABLE: the export names which of them moved.
    bom_hashes: dict[str, str] = {}
    parameter_table_hash: str | None = None
    #: Weak fingerprint of the databases + LCIA methods this run used, taken
    #: at COMPUTE time. See ``mapper/core/database_fingerprint.py`` for what it
    #: does and does NOT detect -- it is not evidence of integrity.
    data_fingerprint: dict | None = None


# ── Monte Carlo uncertainty propagation (single-product) ─────────────────────


class ArchetypeLCAMethodDistribution(BaseModel):
    """One indicator's Monte Carlo distribution.

    ``deterministic`` is the ordinary point score for the SAME configuration,
    carried alongside so the UI can show them together. The median should land
    near it; a large gap means something is wrong with the sampling and is a
    free correctness check, so it is surfaced rather than hidden.
    """
    method: list[str]
    method_label: str
    unit: str
    deterministic: float
    median: float
    mean: float
    p2_5: float
    p25: float
    p75: float
    p97_5: float
    #: Squared geometric standard deviation, ``exp(2*sigma)`` -- ecoinvent's
    #: convention and the same definition the pedigree input side uses, so an
    #: output GSD2 and a scored input GSD2 are the same statistic. The 95%
    #: interval spans APPROXIMATELY median / and x this, the approximation
    #: being 2 for 1.96; for the exact figure read ``dispersion_95``.
    gsd2: float
    #: Empirical upper 95% multiplier, ``p97.5 / median``, straight off the
    #: percentiles. Assumes nothing about the shape -- which matters, because
    #: a sum of lognormals is not lognormal and the two do diverge (measured
    #: on B0: gsd2 1.42748 against dispersion_95 1.51082). Defaults to 0.0 so
    #: a stored result from before the field existed deserialises.
    dispersion_95: float = 0.0
    n_iterations: int
    seed: int
    #: Retained draws, in iteration order. Optional because 1000 floats per
    #: indicator x 16 indicators is a large response; the UI asks for them only
    #: when it needs a histogram.
    samples: list[float] | None = None


class VarianceContributor(BaseModel):
    """One row's or parameter's share of the OUTPUT variance.

    Estimated by the standard one-at-a-time correlation decomposition: the
    squared Spearman correlation between that input's draws and the output,
    normalised across contributors. It is an attribution of the spread, not an
    exact variance decomposition -- the inputs are not orthogonal -- so the
    shares are labelled as approximate in the UI.
    """
    name: str
    kind: Literal["row", "parameter"]
    share: float
    #: ``exp(2*sigma)`` of THIS input, the same definition as the output-side
    #: ``ArchetypeLCAMethodDistribution.gsd2``.
    gsd2: float


class MonteCarloRequest(BaseModel):
    archetype_id: str
    methods: list[list[str]]
    scope: Literal["inflows", "stock", "outflows", "all"] = "all"
    amount: float = 1.0
    stage_amounts: dict[str, float] = {}
    basis_amounts: dict[str, float] | None = None
    parameter_scenario: str | None = None
    compute_database: str | None = None
    iterations: int = 1000
    seed: int | None = None
    #: Retain and return the per-iteration draws (needed for the histogram).
    keep_samples: bool = True
    #: Also estimate which rows/parameters drive the spread.
    variance_contributions: bool = True


class ScoredInput(BaseModel):
    """One row or parameter that carried uncertainty, as SCORED AT RUN TIME.

    Captured on the result rather than resolved at export time. The material
    library and the parameter table are both editable, so resolving later would
    describe the CURRENT scores and silently mis-describe the run -- which is
    the opposite of what a reproducibility record is for.
    """
    name: str
    kind: Literal["row", "parameter"]
    #: indicator -> 1..5. Empty when the uncertainty came from a direct gsd2.
    pedigree: dict[str, int] = {}
    basic_variance: float = 0.0
    #: The resulting squared geometric standard deviation, ``exp(2*sigma)``
    #: -- the same definition used on the output side.
    gsd2: float = 1.0
    #: True when a row inherited its score from the material-name library
    #: rather than carrying its own. Display only; the draw is identical.
    inherited: bool = False


class MonteCarloResult(BaseModel):
    archetype_id: str
    archetype_name: str
    scope: str
    n_iterations: int
    seed: int
    elapsed_seconds: float = 0.0
    compute_database: str | None = None
    parameter_scenario: str | None = None
    #: Year the archetype's quantities were resolved at (learning rate,
    #: milestones, rebound, keyframed parameters). None = as entered.
    foreground_year: int | None = None
    #: Materials in scope whose quantity changes over time. None = not recorded:
    #: the result predates 0.5.6 and may have ignored them.
    evolving_materials: int | None = None
    distributions: list[ArchetypeLCAMethodDistribution]
    contributors: list[VarianceContributor] = []
    #: How many foreground rows / parameters actually carried uncertainty.
    #: Zero on both means the run varied the BACKGROUND only, which is a
    #: legitimate configuration but worth saying out loud in the UI.
    rows_with_uncertainty: int = 0
    #: How many of those inherited from the material library rather than
    #: carrying their own score. Display only -- an inherited score is drawn
    #: exactly like a typed one.
    rows_inherited: int = 0
    parameters_with_uncertainty: int = 0
    #: Exactly what carried uncertainty, so the workbook is self-contained.
    scored_inputs: list[ScoredInput] = []
    warnings: list[str] = []
    #: Indicators this result cannot speak for: a PARTIAL authored activity it
    #: used has no flow characterised by that method, so its contribution is
    #: unknown, not zero. An annotation -- never changes a number.
    coverage_gaps: list[CoverageGap] | None = None  # None = not recorded (pre-check result)
    #: Authored exchanges this run used and where their uncertainty came from
    #: (``ecoinvent`` or ``supplied``). Empty when the run used none.
    authored_uncertainty: list[AuthoredUncertainty] = Field(default_factory=list)
    #: Compute-time provenance. ``None`` on results stored before this
    #: shipped -- a builder writes "not recorded", NEVER today's date.
    computed_at: str | None = None          # ISO-8601 UTC
    mapper_version: str | None = None
    #: See ``ArchetypeLCACalculateResult.basis_amounts``.
    basis_amounts: dict[str, float] | None = None
    use_phase_basis: str | None = None
    stage_amounts: dict[str, float] = {}
    #: Content hashes of what produced this result, at COMPUTE time.
    #: ``{archetype_id: "bom:v1:<hex>"}`` and ``"param:v1:<hex>"``. Two, not
    #: one, so a change is ATTRIBUTABLE: the export names which of them moved.
    bom_hashes: dict[str, str] = {}
    parameter_table_hash: str | None = None
    #: Weak fingerprint of the databases + LCIA methods this run used, taken
    #: at COMPUTE time. See ``mapper/core/database_fingerprint.py`` for what it
    #: does and does NOT detect -- it is not evidence of integrity.
    data_fingerprint: dict | None = None


class MonteCarloStartResponse(BaseModel):
    task_id: str


class PedigreeTableResponse(BaseModel):
    """The pedigree constants, served so the UI has ONE table, not a copy.

    A second hard-coded table in the frontend would drift the moment either
    side is edited, and the drift would be invisible: both would produce
    plausible GSD^2 values. The UI computes its live preview from this payload
    and from nothing else.
    """
    indicators: list[str]
    #: indicator -> factor by score 1..5. Score 1 is always 1.0 (no contribution).
    factors: dict[str, list[float]]
    default_basic_variance: float
    #: Rendered for the UI's own explanatory text so the /2 convention is
    #: stated where someone reading a score can see it.
    convention: str


class MaterialScoringScope(BaseModel):
    """What the material-name table can and cannot reach, for THIS project.

    The table lists only LITERAL rows: an expression row inherits its
    uncertainty from the parameters in its expression and can never carry its
    own. On a heavily parameterised project that makes the table nearly empty
    while most of the model is elsewhere, and a bare list gives no hint why --
    Battery Circularity shows 2 names against 140 expression rows. The counts
    travel with the list so the UI can say which situation the user is in
    instead of a generic sentence.
    """
    #: Distinct literal material names, computed on the SPLICED tree.
    materials: list[str] = []
    #: Material rows whose quantity is a parameter expression.
    expression_rows: int = 0
    #: Distinct names among those, which is what the user would scroll.
    expression_names: int = 0
    #: Literal material ROWS, as opposed to distinct names.
    literal_rows: int = 0
    archetypes: int = 0


class UnscoredMaterial(BaseModel):
    """An unscored material and what it costs in coverage."""
    name: str
    #: Share of the archetype's total |impact| this material accounts for.
    share: float
    impact: float


class PedigreeCoverage(BaseModel):
    """How much of a result's basis is actually assessed.

    Two figures, and the second is the one that matters. A row count says how
    much clicking has been done; an IMPACT-WEIGHTED share says how much of the
    answer rests on assessed data — which is both where the next hour of
    scoring is worth spending, and what makes a reported GSD^2 legible instead
    of implied.
    """
    #: Distinct literal material names across the whole project — the size of
    #: the scoring job, not of this archetype.
    materials_total: int
    materials_scored: int
    #: Distinct names in THIS archetype, and how many of them are scored.
    archetype_materials_total: int
    archetype_materials_scored: int
    #: Share of this archetype's total |impact| carried by scored rows.
    #: ``None`` when the archetype has NO scoreable rows at all -- every row is
    #: a parameter expression. That is categorically different from 0%, which
    #: says there is something here you could score and have not; None says
    #: there is nothing to score and the uncertainty lives in the parameters.
    impact_share: float | None
    method_label: str
    unit: str
    #: Biggest unscored contributors first — where scoring pays most.
    top_unscored: list[UnscoredMaterial] = []


class MonteCarloExportRequest(BaseModel):
    result: MonteCarloResult
    #: Impact-weighted scoring coverage for the same archetype and indicator.
    #: Optional because the export must still work if the coverage call failed;
    #: the Summary then says so rather than omitting the row.
    coverage: PedigreeCoverage | None = None


class ItemDistribution(BaseModel):
    """One comparison item's marginal, per indicator."""
    archetype_id: str
    archetype_name: str
    distributions: list[ArchetypeLCAMethodDistribution]
    #: Materials in scope whose quantity changes over time. None = not recorded:
    #: the result predates 0.5.6 and may have ignored them.
    evolving_materials: int | None = None
    #: Indicators this result cannot speak for: a PARTIAL authored activity it
    #: used has no flow characterised by that method, so its contribution is
    #: unknown, not zero. An annotation -- never changes a number.
    coverage_gaps: list[CoverageGap] | None = None  # None = not recorded (pre-check result)
    #: Authored exchanges this run used and where their uncertainty came from
    #: (``ecoinvent`` or ``supplied``). Empty when the run used none.
    authored_uncertainty: list[AuthoredUncertainty] = Field(default_factory=list)


class PairwiseDifference(BaseModel):
    """The distribution of (a - b), which is what a comparison is asking.

    The headline result of a paired run, not a derived extra. Because both
    items are solved against the SAME sampled matrices each iteration, this
    difference is meaningful -- under independent draws a shared driver takes
    two different values in one iteration and the difference is inflated by the
    decorrelation rather than by any real uncertainty.
    """
    method: list[str]
    method_label: str
    unit: str
    a_id: str
    a_name: str
    b_id: str
    b_name: str
    #: Deterministic a - b, for the same comparison the distribution makes.
    deterministic: float
    median: float
    mean: float
    p2_5: float
    p25: float
    p75: float
    p97_5: float
    #: Share of iterations where a < b. The statement the run supports:
    #: "A is lower than A0 in 100% of iterations".
    fraction_a_lower: float
    #: Pearson correlation of the two items' per-iteration scores.
    #: INFORMATIVE, not a warning. A weakly correlated pair gives a genuinely
    #: wide difference and that is correct; the correlation tells the reader
    #: where the precision comes from.
    correlation: float


class MonteCarloMultiRequest(BaseModel):
    """Paired multi-item uncertainty. There is no independent mode."""
    archetype_ids: list[str]
    methods: list[list[str]]
    scope: Literal["inflows", "stock", "outflows", "all"] = "all"
    stage_amounts: dict[str, dict[str, float]] = {}
    basis_amounts: dict[str, float] | None = None
    parameter_scenario: str | None = None
    compute_database: str | None = None
    iterations: int = 1000
    #: ONE seed for the whole job. It defines the shared draw sequence every
    #: item is solved against, so it cannot be per-item.
    seed: int | None = None
    keep_samples: bool = True


class MonteCarloMultiResult(BaseModel):
    scope: str
    n_iterations: int
    seed: int
    elapsed_seconds: float = 0.0
    compute_database: str | None = None
    parameter_scenario: str | None = None
    #: Year the archetype's quantities were resolved at (learning rate,
    #: milestones, rebound, keyframed parameters). None = as entered.
    foreground_year: int | None = None
    #: In the order the comparison listed them.
    items: list[ItemDistribution]
    #: Every ordered pair (i, j) with i before j in comparison order.
    differences: list[PairwiseDifference]
    warnings: list[str] = []
    #: Compute-time provenance. ``None`` on results stored before this
    #: shipped -- a builder writes "not recorded", NEVER today's date.
    computed_at: str | None = None          # ISO-8601 UTC
    mapper_version: str | None = None
    #: Brought up to its single-item sibling. The paired path SAMPLES the
    #: foreground (it did not, until the foreground patch), so it must also
    #: record WHAT was scored -- otherwise the run is unreproducible in
    #: exactly the mode where the scoring matters most.
    scored_inputs: list[ScoredInput] = []
    rows_with_uncertainty: int = 0
    rows_inherited: int = 0
    parameters_with_uncertainty: int = 0
    #: Per item, keyed by archetype id (the request takes them that way).
    stage_amounts: dict[str, dict[str, float]] = {}
    basis_amounts: dict[str, float] | None = None
    use_phase_basis: str | None = None
    #: Content hashes of what produced this result, at COMPUTE time.
    #: ``{archetype_id: "bom:v1:<hex>"}`` and ``"param:v1:<hex>"``. Two, not
    #: one, so a change is ATTRIBUTABLE: the export names which of them moved.
    bom_hashes: dict[str, str] = {}
    parameter_table_hash: str | None = None
    #: Weak fingerprint of the databases + LCIA methods this run used, taken
    #: at COMPUTE time. See ``mapper/core/database_fingerprint.py`` for what it
    #: does and does NOT detect -- it is not evidence of integrity.
    data_fingerprint: dict | None = None


class MonteCarloMultiExportRequest(BaseModel):
    result: MonteCarloMultiResult


class ArchetypeLCAExportRequest(BaseModel):
    results: list[ArchetypeLCACalculateResult]


# ── Single-product continuous-horizon trajectory (Stage B.1) ───────────────────
# Computes ONE archetype year-by-year across a prospective trajectory's anchor
# span (the single-product analogue of the system-level ProjectedImpactPanel),
# so the frontend can render a smooth full-horizon curve instead of only the
# discrete premise-anchor vintages. TOTALS ONLY per year — per-activity stage /
# material breakdown stays single-year (computed via calculate_archetype_lca).
class ArchetypeTrajectoryRequest(BaseModel):
    archetype_id: str
    scope: Literal["inflows", "stock", "outflows", "all"] = "all"
    amount: float = 1.0
    stage_amounts: dict[str, float] = {}
    methods: list[list[str]]
    parameter_scenario: str | None = None
    #: See ``ArchetypeLCACalculateRequest.basis_amounts``.
    basis_amounts: dict[str, float] | None = None
    # Prospective trajectory: every premise DB matching this triple becomes an
    # anchor; the per-year loop spans min..max anchor year (annual step).
    base_db: str
    iam: str
    ssp: str
    # block = nearest-earlier anchor DB (step); interpolate = linear blend of
    # the two bracketing anchors' per-method scores (default).
    temporal_mode: Literal["block", "interpolate"] = "interpolate"
    # Optional narrowing of the rendered horizon to [year_start, year_end].
    # Clamped to the anchor span — no extrapolation outside it.
    year_start: int | None = None
    year_end: int | None = None


class ArchetypeTrajectoryMethodScore(BaseModel):
    method: list[str]
    method_label: str
    score: float
    unit: str


class ArchetypeTrajectoryYear(BaseModel):
    year: int
    method_scores: list[ArchetypeTrajectoryMethodScore]


class ArchetypeTrajectoryResult(BaseModel):
    archetype_id: str
    archetype_name: str
    scope: str
    base_db: str
    iam: str
    ssp: str
    temporal_mode: str
    parameter_scenario: str | None = None
    # Premise-anchor years backing the trajectory (sorted). The curve passes
    # through the discrete single-DB values at these years.
    anchor_years: list[int]
    years: list[ArchetypeTrajectoryYear]
    elapsed_seconds: float = 0.0
    warnings: list[str] = []
    #: How the links to the base were found in each anchor database (one per anchor year)
    #: (core/prospective_links.py). Empty when no prospective database is used.
    link_translation: list[LinkTranslationSummary] = Field(default_factory=list)
    #: Compute-time provenance. ``None`` on results stored before this
    #: shipped -- a builder writes "not recorded", NEVER today's date.
    computed_at: str | None = None          # ISO-8601 UTC
    mapper_version: str | None = None
    stage_amounts: dict[str, float] | None = None
    basis_amounts: dict[str, float] | None = None
    use_phase_basis: str | None = None
    #: Content hashes of what produced this result, at COMPUTE time.
    #: ``{archetype_id: "bom:v1:<hex>"}`` and ``"param:v1:<hex>"``. Two, not
    #: one, so a change is ATTRIBUTABLE: the export names which of them moved.
    bom_hashes: dict[str, str] = {}
    parameter_table_hash: str | None = None
    #: Weak fingerprint of the databases + LCIA methods this run used, taken
    #: at COMPUTE time. See ``mapper/core/database_fingerprint.py`` for what it
    #: does and does NOT detect -- it is not evidence of integrity.
    data_fingerprint: dict | None = None


# ── Multi-Product LCA Comparison (Patch 4AG.1) ─────────────────────────────────
#
# Computes N independent LCAs (mixed archetype + activity items) for
# side-by-side comparison. Distinct from the existing
# `/lca/calculate-activities` endpoint, which treats N activities as a
# SINGLE combined demand (one LCA, contributions sum to the total) —
# the multi-product endpoint treats N items as N SEPARATE LCAs (one
# LCA per item, results compared side-by-side).
#
# Architecture: single endpoint with a discriminated-union item type.
# Backend dispatches each item to the existing single-product compute
# path (`calculate_archetype_lca` / `calculate_activity_lca`); per-item
# errors are isolated — one item's failure doesn't abort the others.
#
# Out of scope (deferred per Patch 4AG plan):
#   - Configuration template save for multi-item selections
#   - Saved sessions for multi-item comparisons
#   - Cross-database direct comparison
#   - Static→Projected multi-item inheritance
#   - Multi-item AESA characterization


class ArchetypeProductItem(BaseModel):
    """One archetype in a multi-product compute request."""
    type: Literal["archetype"] = "archetype"
    archetype_id: str
    # Optional per-item overrides; when None the request-level defaults
    # (or the archetype's own defaults) apply.
    stage_amounts: dict[str, float] | None = None
    parameter_scenario: str | None = None


class ActivityProductItem(BaseModel):
    """One technosphere activity in a multi-product compute request.

    Per-item-vintage model: an activity can appear as several items, one
    per database `vintage` — the base ecoinvent (static) and/or premise
    SSP×year databases. Each item names its own `database`; the existing
    activity compute path resolves the activity in that DB by `code`
    (premise preserves codes) and computes against it. No prospective
    re-resolution is reimplemented here — the frontend picks the concrete
    premise DB name from the pLCA registry (the same registry
    `_resolve_prospective_dbs` reads).
    """
    type: Literal["activity"] = "activity"
    database: str
    code: str
    amount: float = 1.0
    # Per-item vintage label for charts / tables, composed into the result
    # label so two vintages of one activity don't collide on a chart axis
    # (e.g. "ecoinvent", "SSP1 2040"). Frontend-owned display concept; None
    # for plain single-vintage callers (backward compat).
    vintage_label: str | None = None


# Discriminated union — Pydantic 2 picks the right model based on `type`.
ProductItem = Annotated[
    ArchetypeProductItem | ActivityProductItem,
    Field(discriminator="type"),
]


class MultiProductLCARequest(BaseModel):
    """Request body for `POST /lca/calculate-multi-product`."""
    items: list[ProductItem]
    methods: list[list[str]]
    # `scope` applies to ARCHETYPE items only — activity items have no
    # lifecycle stages, so the field is ignored when dispatching to the
    # activity compute path. Accepts the same values as
    # `ArchetypeLCACalculateRequest.scope`.
    scope: Literal["inflows", "stock", "outflows", "all"] = "all"
    # Optional shared prospective LCI database; threaded through to
    # archetype items. Activity items ignore the field today (the
    # activity compute path doesn't accept `compute_database`); a
    # future patch may add it.
    compute_database: str | None = None


class MultiProductItemResult(BaseModel):
    """One item's result in the multi-product fan-out envelope.

    Status discriminator + optional payload — the response is
    self-describing per item: a successful entry carries one of
    `archetype_result` / `activity_result`; a failed entry carries
    `error_message` and both payload fields are None.
    """
    type: Literal["archetype", "activity"]
    # Stable identifier for the UI to key per-item state. Archetype:
    # `archetype_id`. Activity: `"{database}|{code}"`.
    item_id: str
    # Human-readable label for chart axes / table headers. Archetype:
    # `archetype_name`. Activity: ecoinvent reference product or name.
    label: str
    status: Literal["success", "error"]
    error_message: str | None = None
    # Discriminated payload. Exactly one is non-null when status="success";
    # both are None when status="error".
    archetype_result: ArchetypeLCACalculateResult | None = None
    activity_result: ActivityLCAResult | None = None


class MultiProductLCAResult(BaseModel):
    """Response envelope for the multi-product fan-out."""
    items: list[MultiProductItemResult]
    elapsed_seconds: float = 0.0
    # Aggregate counters for at-a-glance status. `success_count +
    # error_count == len(items)`.
    success_count: int = 0
    error_count: int = 0
    #: Compute-time provenance. ``None`` on results stored before this
    #: shipped -- a builder writes "not recorded", NEVER today's date.
    computed_at: str | None = None          # ISO-8601 UTC
    mapper_version: str | None = None
    #: Content hashes of what produced this result, at COMPUTE time.
    #: ``{archetype_id: "bom:v1:<hex>"}`` and ``"param:v1:<hex>"``. Two, not
    #: one, so a change is ATTRIBUTABLE: the export names which of them moved.
    bom_hashes: dict[str, str] = {}
    parameter_table_hash: str | None = None
    #: Weak fingerprint of the databases + LCIA methods this run used, taken
    #: at COMPUTE time. See ``mapper/core/database_fingerprint.py`` for what it
    #: does and does NOT detect -- it is not evidence of integrity.
    data_fingerprint: dict | None = None


class StageAmountsMeta(BaseModel):
    """Per-item stage-amount provenance for the multi-product export
    (Patch 5J). The compute result echoes only the resolved per-stage
    ``amounts`` map; ``preset`` ('1year'/'lifetime'/'custom') and
    ``lifetime`` are frontend-only concepts the user picked, so they're
    threaded through the export request to make the run reproducible from
    the export alone."""
    #: "1year" | "custom". ("lifetime" was a preset until it was removed: not
    #: every product lives 15 years, so the years are now always entered under
    #: Custom. A meta carrying it is a result made before that, and still reads.)
    preset: str = "custom"
    #: The YEARS the per-year stages were set to: entered under Custom (or the
    #: lifetime of a legacy "lifetime" result). ``None`` when none were entered,
    #: or under "1year" -- and then the exports say "not used" rather than
    #: print a number the calculation never read.
    lifetime: float | None = None
    #: The parameter the lifetime was taken from, when the editor referenced
    #: one (e.g. ``lifetime_yr``). ``None`` = the typed value.
    lifetime_param: str | None = None
    amounts: dict[str, float] = {}

    def entered_years(self) -> float | None:
        """The years this run's per-year stages were set to, or None.

        The one reading of ``preset`` + ``lifetime`` the exports and AESA's
        per-year basis share, so the two cannot disagree on whether a run
        carries a lifetime."""
        if self.preset == "1year" or self.lifetime is None:
            return None
        return float(self.lifetime)


class ActivityVintageMeta(BaseModel):
    """Per-item vintage provenance for the multi-product export (activity
    mode). Each activity item is computed against ITS OWN database — base
    ecoinvent (static) or a premise SSP×year vintage. The result echoes only
    the database name; ``base_database`` / ``iam`` / ``ssp`` / ``year`` are
    frontend-resolved (from the pLCA registry) display/provenance concepts, so
    they're threaded through the export to make the run reproducible (which DB
    each item used). Mirrors the StageAmountsMeta pattern (5J)."""
    label: str = ""                 # e.g. "ecoinvent", "SSP1 2040"
    database: str = ""              # the concrete DB the item computed against
    base_database: str | None = None
    iam: str | None = None
    ssp: str | None = None
    year: int | None = None


class MultiProductExportRequest(BaseModel):
    """Body for ``POST /impact/export-multi-product`` (Patch 4AG.4).

    The frontend assembles this envelope from the in-memory
    ``MultiProductLCAResult`` plus the configuration metadata that the
    user picked at compute time (scope, compute_database). Backend
    re-uses these to build the Configuration sheet in the workbook.
    """
    result: MultiProductLCAResult
    # Sensitivity cases. `result` stays the Base envelope so every existing
    # consumer is unaffected; when this map is supplied the data sheets gain a
    # leading `Sensitivity case` column and carry one row-block per case.
    # Absent or single-entry → the workbook is byte-identical to before.
    results_by_case: dict[str, MultiProductLCAResult] | None = None
    case_order: list[str] = Field(default_factory=list)
    scope: str = "all"
    compute_database: str | None = None
    # Optional ISO-8601 timestamp the frontend captures at compute
    # time. When None, the workbook builder uses the request-handling
    # time instead.
    computed_at: str | None = None
    # Patch 5J — per-item stage-amount provenance, keyed by item_id (which is
    # the archetype_id for archetype items). Captures preset + lifetime +
    # resolved amounts so the "Stage amounts" sheet can reproduce the run.
    # Optional for backward compatibility: when absent, the builder falls back
    # to the per-stage amounts the result already echoes.
    stage_amounts_meta: dict[str, StageAmountsMeta] | None = None
    # Per-item vintage provenance (activity mode), keyed by item_id
    # ("{database}|{code}"). Records which database/SSP/year each activity item
    # used. Optional for backward compat: absent → no Vintage sheet (the wide
    # sheet still shows the DB via item labels).
    activity_vintage_meta: dict[str, ActivityVintageMeta] | None = None


# ── Contribution Analysis (Single-Product LCA) ──────────────────────────────


class ContributionAnalysisRequest(BaseModel):
    """Run contribution analysis on either a single ecoinvent activity or an
    archetype BOM (scope-filtered)."""
    target_type: str  # "activity" | "archetype"
    # Activity target — ``database`` here is the activity's *source* database
    # (where the (db, code) key is canonically defined, typically base ecoinvent).
    database: str | None = None
    code: str | None = None
    amount: float = 1.0
    # Archetype target
    archetype_id: str | None = None
    scope: str = "all"  # "inflows" | "stock" | "outflows" | "all"
    stage_amounts: dict[str, float] | None = None
    # Which parameter sensitivity case to resolve the BOM against. None and
    # "Base" both mean Base. It is part of the cache key, because it changes
    # the resolved quantities and therefore the result -- not just its label.
    parameter_scenario: str | None = None
    year: int | None = None  # informational; part of cache key
    # Database to compute *against*. When set and different from the activity's
    # source database, keys are translated (db, code) → (compute_database, code)
    # to run against a premise-generated prospective database. When None or
    # equal to the source DB, the source DB is used (current behavior).
    compute_database: str | None = None
    # Method + presentation
    method: list[str]
    limit: int = 10
    cutoff: float = 0.005
    max_depth: int = 6
    # Maximum nodes returned by the Sankey supply-chain graph. The cycle-safe
    # BFS discovers the full forward DAG up to ``max_depth``; if the result
    # exceeds this cap, the response is pruned by edge value (best-first from
    # the root). 200 is enough for almost every non-market activity; bump to
    # ~600 for markets with high regional branching. Hard upper bound is 1000
    # to keep payloads reasonable and the d3-sankey layout responsive.
    max_nodes: int = Field(default=200, ge=10, le=1000)


class TechnosphereContributionItem(BaseModel):
    activity_name: str
    activity_key: str
    location: str
    amount: float
    unit: str
    percentage: float


class BiosphereContributionItem(BaseModel):
    flow_name: str
    flow_key: str
    categories: list[str] = []
    compartment: str = ""
    subcompartment: str = ""
    inventory_amount: float
    inventory_unit: str
    amount: float
    unit: str
    percentage: float


class ContributionTreeNode(BaseModel):
    name: str
    key: str
    location: str = ""
    amount: float
    unit: str
    score: float
    unit_score: str
    percentage: float
    children: list["ContributionTreeNode"] = []


class StageContribution(BaseModel):
    """Per-lifecycle-stage characterised score for an archetype contribution
    analysis. Sum of ``score`` across stages equals the aggregate result score
    to within numerical precision (LCA is linear in the demand vector)."""
    stage: str
    score: float
    unit: str = ""
    percentage: float = 0.0


class ContributionAnalysisResult(BaseModel):
    # Discriminator — explicit so future product-based AESA can dispatch on
    # ``result_type`` rather than duck-typing the shape. Mirrors
    # ``ImpactAssessmentResult.result_type = "system_level"``.
    result_type: Literal["single_product"] = "single_product"

    target_type: str
    target_label: str
    method: list[str]
    method_unit: str
    score: float
    scope: str = "all"
    year: int | None = None
    #: Year the archetype's quantities were resolved at (learning rate,
    #: milestones, rebound, keyframed parameters). None = as entered.
    foreground_year: int | None = None
    #: Materials in scope whose quantity changes over time. None = an activity
    #: target, or not recorded: a result from before 0.5.6 may have ignored them.
    evolving_materials: int | None = None
    # Database the result was computed against (None when the request didn't
    # specify one — e.g. archetype targets that compute through whichever
    # databases the BOM activities point to).
    compute_database: str | None = None
    # Echoed back so a stored result records WHICH sensitivity case produced
    # it. A contribution result that cannot say that is not reproducible.
    parameter_scenario: str | None = None
    top_technosphere: ContributionsResponse
    top_biosphere: list[BiosphereContributionItem]
    biosphere_rest_amount: float = 0.0
    biosphere_rest_percentage: float = 0.0
    supply_chain_sankey: SankeyData
    supply_chain_tree: ContributionTreeNode
    # Per-stage breakdown for archetype targets (Manufacturing / Use Phase /
    # Maintenance / End of Life, etc., scaled by ``stage_amounts``). Empty for
    # activity targets, which have no inherent stages.
    by_stage: list[StageContribution] = Field(default_factory=list)
    cutoff: float
    max_depth: int
    #: Wall time of the run that produced this result (loading, factorisation, solves,
    #: attribution, tree). A result served from the in-memory cache carries the time of
    #: the original run, not the lookup.
    elapsed_seconds: float = 0.0
    #: True when this response was served from the in-memory cache (``elapsed_seconds``
    #: is then the original run's time).
    cached: bool = False
    # Non-fatal warnings collected during computation.
    warnings: list[str] = Field(default_factory=list)
    #: How the links to the base were found in each prospective database
    #: (core/prospective_links.py). Empty when no prospective database is used.
    link_translation: list[LinkTranslationSummary] = Field(default_factory=list)
    #: Whether the indicator rests on a partial authored activity. None = not
    #: recorded (a result stored before the check existed).
    coverage_gaps: list[CoverageGap] | None = None
    # Reproducibility fields — must be readable in isolation 6+ months later.
    computed_at: str | None = None  # ISO-8601 UTC
    mapper_version: str | None = None

    def to_persistable_dict(self) -> dict:
        """Session-independent serialization. Strips ephemeral cache/task ids
        if any are added later (none today). Use this when archiving a result
        for paper reproducibility — its shape stays meaningful even if the
        in-memory cache or task registry no longer exists."""
        return self.model_dump(exclude={"cache_key", "task_id"})


class ContributionAnalysisExportRequest(BaseModel):
    result: ContributionAnalysisResult


# ── Multi-year contribution analysis ──────────────────────────────────────


class MultiYearContributionRequest(BaseModel):
    """Run contribution analysis for the same target across multiple years
    against a prospective-database family. The fully-qualified DB for each
    year is built as ``f"{compute_database_pattern}_{year}"``."""
    target_type: str  # "activity" | "archetype"
    database: str | None = None
    code: str | None = None
    amount: float = 1.0
    archetype_id: str | None = None
    scope: str = "all"
    stage_amounts: dict[str, float] | None = None
    # IAM × pathway pattern WITHOUT trailing year (e.g.
    # ``ecoinvent-3.10-cutoff_premise_remind_ssp2-pkbudg1150``). The endpoint
    # builds ``f"{pattern}_{year}"`` for each year. When None, every year
    # computes against the source DB (useful for static-DB trajectories where
    # only BOM expressions vary across years).
    compute_database_pattern: str | None = None
    years: list[int] = Field(default_factory=list)
    method: list[str]
    limit: int = 10
    # Multi-year is for trajectory comparison; single-year is for deep
    # contribution analysis. Different defaults, same code path. Depth-by-depth
    # impact accounting on ICEV-Petrol × REMIND SSP2-PkBudg1150 2025 showed:
    #   - Climate (GWP100): tree converges by depth=4 — largest hidden
    #     depth-5/6 node is 8.5% of root, median 1.1%.
    #   - Ecotoxicity (CTUe freshwater): long-tailed — largest hidden
    #     depth-5/6 node is 25.5% of root. Depth=4 hides too much.
    # Depth=5 is the conservative middle ground: still cheaper than depth=6
    # (which costs ~9 min on a 6-year ecoinvent 3.10 run), captures convergence
    # on long-tailed methods, and only loses the deepest tier of attribution.
    # For deeper analysis on toxicity-class methods, users should switch to
    # the single-year tab (depth=6, cutoff=0.005).
    cutoff: float = 0.01
    max_depth: int = 5
    max_nodes: int = Field(default=200, ge=10, le=1000)


class MultiYearTrajectoryPoint(BaseModel):
    year: int
    score: float
    compute_database: str | None = None
    # True when the per-year computation produced any warnings (e.g. partial
    # translation fallbacks). Used by the frontend to flag points on the
    # trajectory chart with a warning marker.
    has_warnings: bool = False


class MultiYearEvolutionItem(BaseModel):
    """One contributor tracked across years. ``activity_key`` is the union
    over all years' top contributors — a key may be in the top-N for some
    years and not others; missing-year entries get amount=0/score=0."""
    activity_key: str
    activity_name: str
    location: str = ""
    unit: str = ""
    # Year → score contribution. Years without an entry get 0.
    by_year: dict[str, float] = Field(default_factory=dict)


class MultiYearContributionResult(BaseModel):
    """Result of a multi-year single-product contribution analysis. Carries
    the per-year ContributionAnalysisResult dict plus pre-computed trajectory
    + evolution views ready for charting."""
    result_type: Literal["multi_year_single_product"] = "multi_year_single_product"

    target_type: str
    target_label: str
    method: list[str]
    method_unit: str
    compute_database_pattern: str | None = None
    years: list[int]
    # Year (str) → full per-year ContributionAnalysisResult. Keyed by
    # str(year) so the JSON payload is well-formed (Pydantic refuses int keys
    # at the model boundary).
    results: dict[str, ContributionAnalysisResult] = Field(default_factory=dict)
    trajectory: list[MultiYearTrajectoryPoint] = Field(default_factory=list)
    evolution: list[MultiYearEvolutionItem] = Field(default_factory=list)
    cutoff: float
    max_depth: int
    elapsed_seconds: float = 0.0
    #: True when every year was served from the cache; ``elapsed_seconds`` is then the sum of
    #: the years' original run times.
    cached: bool = False
    # Aggregated warnings across years (deduplicated, year-prefixed).
    warnings: list[str] = Field(default_factory=list)
    computed_at: str | None = None
    mapper_version: str | None = None

    def to_persistable_dict(self) -> dict:
        return self.model_dump(exclude={"cache_key", "task_id"})


class CancelledTaskResponse(BaseModel):
    """Body discriminator returned by result-fetch endpoints when a task
    ended via cancellation. HTTP 200 (cancellation is an expected outcome
    of a long-running task, not a server error). The frontend keys off
    ``cancelled: true`` to render a Stopped state without parsing the
    success-shaped result."""
    cancelled: Literal[True] = True
    task_id: str


class MultiYearContributionTaskStarted(BaseModel):
    task_id: str
    planned_years: list[int]
    compute_databases: list[str]


class MultiYearContributionExportRequest(BaseModel):
    result: MultiYearContributionResult


# ── Single-product Impact Assessment exports (Patch 4G) ─────────────────────
# The single-product tab in Impact Assessment has its own three sub-tabs
# (Static Background / Prospective Background / Comparison). Each sub-tab
# gets its own export builder, paralleling the per-axis builders for
# system-mode (multi-LCI / multi-DSM / multi-paired / multi-param).
# Frontend assembles the full payload (including any multi-parameter
# sensitivity scenarios that live in panel-local state) and POSTs it to
# the matching endpoint. Stage amounts and computation metadata travel
# inside `ArchetypeLCACalculateResult`; the request envelope adds only
# the cross-result framing the builder needs.


class SingleProductStaticScenarioPayload(BaseModel):
    """One sensitivity case worth of Static Background results. ``label``
    is what the user sees on the in-app scenario tab bar (``Base`` for the
    default scenario, otherwise the parameter-set name)."""
    label: str
    result: ArchetypeLCACalculateResult


class SingleProductStaticExportRequest(BaseModel):
    archetype_name: str
    scope: str  # "all" | "inflows" | "stock" | "outflows"
    scenarios: list[SingleProductStaticScenarioPayload]
    # Patch 5K+ — stage-amount provenance (preset + lifetime). Single archetype,
    # so a single instance (not a dict like the multi-item export). Optional;
    # when absent the Configuration block shows preset/lifetime as "—" and the
    # per-stage amounts still come from the result echo. Reuses 5J's type.
    stage_amounts_meta: StageAmountsMeta | None = None


class SingleProductProspectiveRunPayload(BaseModel):
    """Mirrors the frontend ``ProjectedRun`` slot in
    ``useSingleProductImpactStore``. ``year`` may be None when premise
    couldn't tag the database with a year (rare; surfaces as ``—`` in the
    workbook)."""
    db_name: str
    year: int | None = None
    iam: str
    ssp: str
    result: ArchetypeLCACalculateResult


class SingleProductProspectiveExportRequest(BaseModel):
    archetype_name: str
    scope: str
    runs: list[SingleProductProspectiveRunPayload]
    # Patch 5K+ — see SingleProductStaticExportRequest.
    stage_amounts_meta: StageAmountsMeta | None = None


class SingleProductComparisonExportRequest(BaseModel):
    archetype_name: str
    scope: str
    static_result: ArchetypeLCACalculateResult
    projected_runs: list[SingleProductProspectiveRunPayload]
    # Patch 5K+ — see SingleProductStaticExportRequest.
    stage_amounts_meta: StageAmountsMeta | None = None
