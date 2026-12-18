# MApper — Nomenclature & Data Model

> Last updated: April 2026

## Unified Terminology Across Tabs

| Term | Definition | Where it appears | Example |
|------|-----------|-----------------|---------|
| **Project** | A workspace containing databases, archetypes, and MFA systems | Topbar selector | "Danish EV Study" |
| **Database** | An ecoinvent (or other) LCI database imported into the project | Database Explorer tab | "ecoinvent-3.10-cutoff" |
| **Activity** | A single process in a database (ecoinvent terminology) | Database Explorer tab | "steel production, low-alloyed, GLO" |
| **Archetype** | A representative product model with a hierarchical bill of materials. Each archetype describes what one unit of a product is made of across its life cycle. | LCA → Archetypes tab | "BEV-LFP", "ICEV-Petrol" |
| **Stage** | A top-level life cycle phase within an archetype | LCA → Archetypes tab | "Body", "Battery Pack", "Maintenance", "End of Life" |
| **Component** | A sub-assembly within a stage that contains other components or materials | LCA → Archetypes tab | "Cathode", "Drivetrain" |
| **Material** | A leaf node in the BOM tree, linked to an ecoinvent activity | LCA → Archetypes tab | "Lithium Carbonate → 12 kg" |
| **System** | A dynamic stock-flow model tracking a population of items over time | MFA tab | "Danish Automotive Fleet" |
| **Dimension** | A characteristic that defines cohorts in an MFA system | MFA tab | "fuel_type", "size" |
| **Label** | A possible value within a dimension | MFA tab | "BEV-LFP", "Small", "SUV" |
| **Cohort** | A unique combination of dimension labels (excluding age) | MFA tab | "BEV-LFP\|Small" |
| **Mapping** | The link between an MFA cohort and an archetype, with a scaling factor | MFA → Impact Assessment | "BEV-LFP\|Small → BEV-LFP × 1.0" |
| **Scaling Factor** | Multiplier applied to all archetype quantities when mapped to a specific cohort. Accounts for size/weight differences without duplicating archetypes. Default template values: Small=1.00, Sedan=1.30, SUV=1.55. The user may set any value. | MFA → Impact Assessment | Small=1.00, Sedan=1.30, SUV=1.55 |
| **Scope** | Which fleet flow drives the LCA demand vector. One of four values: `inflows` (Manufacturing), `stock` (Operation/Use Phase+Maintenance), `outflows` (End of Life), `all` (sum of all three scope-paired passes). | Impact Assessment | "stock" = active fleet × use-phase BOM |
| **Stage-Scope Attribution** | The keyword-based rule that maps a BOM stage name to a scope. Manufacturing/assembly/production → `inflows`; Use Phase/operation/driving → `stock`; Maintenance/service/repair → `stock`; End of Life/EoL/disposal/recycling → `outflows`. Unknown stages default to `inflows`. | BOM engine | "End of Life" → outflows |
| **Material Evolution** | A rule on a BOMNode that changes its quantity over time. Methods: `fixed` (static), `learning_rate` (compounding annual reduction), `rebound_effect` (compounding annual increase), `milestones` (linear interpolation between year/quantity pairs). | LCA → Archetypes | Battery energy density improving at 3%/yr |
| **Functional Unit (fleet)** | "The provision of private passenger transportation by a fleet of light-duty vehicles, assessed on an annual basis." Impact scores are per year of fleet operation, not per vehicle. | Impact Assessment | 2040 annual impact of Danish fleet |
| **Elapsed Time** | Wall-clock time for an impact calculation, in seconds. Shown as "Calculated in Xm Ys" in the UI. Stored as `elapsed_seconds` in `ImpactAssessmentResult`. | Impact Assessment | "Calculated in 2m 47s" |

## How the pieces connect

```
Database Explorer       LCA (Archetypes)              MFA (Fleet Dynamics)
┌─────────────┐     ┌─────────────────────┐     ┌──────────────────────────┐
│ ecoinvent    │     │ Archetype:          │     │ System:                  │
│ activities   │────▶│ "BEV-LFP"           │     │ "Danish Automotive Fleet" │
│              │     │                     │     │                          │
│ steel prod.  │     │ Stages:             │     │ Cohorts:                 │
│ lithium...   │     │  Manufacturing      │◀───▶│  BEV-LFP|Small  × 1.00  │
│ aluminium... │     │    Body → materials │     │  BEV-LFP|Sedan  × 1.30  │
│              │     │    Battery → mats   │     │  BEV-LFP|SUV    × 1.55  │
│              │     │  Use Phase          │     │  ICEV-Petrol|Small × 1.0 │
│              │     │    Electricity...   │     └──────────────────────────┘
│              │     │  Maintenance        │               │
│              │     │    Tyres...         │               ▼ simulate DSM
│              │     │  End of Life        │     ┌──────────────────────────┐
│              │     │    Treatment...     │     │ per year:                │
└─────────────┘     └─────────────────────┘     │  inflows / stock /       │
                                                 │  outflows per cohort     │
                                                 └──────────────┬───────────┘
                                                                │
                                                                ▼
                                                 Impact Assessment
                                                 (scope × counts × scaling × BOM × LCA)
                                                                │
                                          ┌─────────────────────┴──────────────────┐
                                          ▼                                         ▼
                                 Material Flow Engine                   AESA Dashboard
                                 (kg by material/year)           (vs. planetary boundaries)
```

## Archetype BOM Template (revised)

### Sheet: "BOM"

| Column | Required | Description |
|--------|----------|-------------|
| stage | Yes | Life cycle stage name. Rows with unique stage names define root-level stages. |
| parent | No | Parent component name. Empty for stage roots. For nested components: direct parent name only (not the full path). |
| name | Yes | Component or material name. Must be unique within its parent. |
| type | Yes | `component` (has children) or `material` (leaf, links to ecoinvent) |
| quantity | Yes | Numeric amount per one unit of parent. |
| unit | Yes | Unit of measure: kg, kWh, unit, m², L, etc. |
| ecoinvent_database | Only for materials | Database name in MApper, e.g., "ecoinvent-3.10-cutoff" |
| ecoinvent_code | Only for materials | Activity code from the database |
| ecoinvent_name | Only for materials | Activity name (for readability — not used for linking) |
| ecoinvent_location | Only for materials | Activity location (for readability) |

### Example: BEV-LFP Archetype

```
stage,parent,name,type,quantity,unit,ecoinvent_database,ecoinvent_code,ecoinvent_name,ecoinvent_location
Body,,Body,component,1,unit,,,,
Body,Body,Steel frame,material,350,kg,ecoinvent-3.10-cutoff,abc123,steel production low-alloyed,GLO
Body,Body,Aluminum body panels,material,120,kg,ecoinvent-3.10-cutoff,def456,aluminium production primary,GLO
Body,Body,Glass,material,45,kg,ecoinvent-3.10-cutoff,ghi789,flat glass production,RER
Body,Body,Copper wiring,material,25,kg,ecoinvent-3.10-cutoff,jkl012,copper production primary,GLO
Battery Pack,,Battery Pack,component,1,unit,,,,
Battery Pack,Battery Pack,Cathode (LFP),component,80,kg,,,,
Battery Pack,Cathode (LFP),Iron Phosphate,material,50,kg,ecoinvent-3.10-cutoff,mno345,iron phosphate production,CN
Battery Pack,Cathode (LFP),Lithium Carbonate,material,12,kg,ecoinvent-3.10-cutoff,pqr678,lithium carbonate production,GLO
Battery Pack,Battery Pack,Anode,component,50,kg,,,,
Battery Pack,Anode,Graphite,material,48,kg,ecoinvent-3.10-cutoff,stu901,graphite production,CN
Battery Pack,Battery Pack,Electrolyte,material,30,kg,ecoinvent-3.10-cutoff,vwx234,ethylene carbonate production,GLO
Battery Pack,Battery Pack,Cell Housing,material,25,kg,ecoinvent-3.10-cutoff,yza567,aluminium production primary,GLO
Maintenance,,Maintenance,component,1,unit,,,,
Maintenance,Maintenance,Tire replacements,material,8,unit,ecoinvent-3.10-cutoff,bcd890,synthetic rubber production,GLO
Maintenance,Maintenance,Brake fluid,material,4,kg,ecoinvent-3.10-cutoff,efg123,brake fluid production,RER
End of Life,,End of Life,component,1,unit,,,,
End of Life,End of Life,Vehicle shredding,material,1,unit,ecoinvent-3.10-cutoff,hij456,treatment of vehicle shredding,CH
End of Life,End of Life,Battery recycling,material,1,unit,ecoinvent-3.10-cutoff,klm789,battery recycling hydrometallurgical,GLO
```

### Sheet: "Instructions"

Explains the format, how to find ecoinvent codes in MApper's Database Explorer, 
and notes that materials without ecoinvent fields will be created as unlinked 
(user links them manually in the UI).

### Sheet: "Scaling Reference" (informational)

Shows how the archetype maps to MFA cohorts via scaling. **Default values in the template:**

```
cohort_key,archetype,scaling_factor,notes
BEV-LFP|Small,BEV-LFP,1.00,Base compact car
BEV-LFP|Sedan,BEV-LFP,1.30,Mid-size sedan
BEV-LFP|SUV,BEV-LFP,1.55,Large SUV
```

These are example values in the downloadable template — the user sets actual values when uploading cohort mappings. The formula is: `demand = count × scaling_factor × material_quantity`.

This sheet is informational only — the actual mapping is set via `POST /mfa/systems/{id}/cohort-mappings` or uploaded via `POST /mfa/systems/{id}/cohort-mappings/upload`.

---

## Stage-Scope Attribution Rules

The backend (`bom_engine.stage_to_scope()`) automatically classifies BOM root stages into scopes using keyword matching (case-insensitive substring):

| Stage name pattern | Scope | Fleet flow |
|-------------------|-------|-----------|
| manufactur, production, assembly | `inflows` | New vehicles entering the fleet |
| use phase, use-phase, operation, driving | `stock` | Active vehicles in service |
| maintenance, service, repair | `stock` | Active vehicles in service |
| end of life, end-of-life, eol, disposal, recycl, scrap | `outflows` | Vehicles retiring from the fleet |
| *(unknown)* | `inflows` | Default fallback |

**Scope semantics in `scope="all"`:** The engine runs three passes (inflows+Manufacturing, stock+UsePhase/Maintenance, outflows+EoL) and sums the results. This gives total annual fleet impact including all lifecycle stages.

---

## Key Methodology Notes (Danish Fleet Case Study)

These are project-specific choices documented here for traceability:

- **Functional Unit:** "The provision of private passenger transportation in Denmark by means of light-duty vehicles, assessed on an annual basis over the period 2025–2050"
- **System model:** Cut-off (no recycling credits at EoL — consistent across all archetypes)
- **Battery transport to recycling:** 100 km distance, per-pack-mass tkm ecoinvent activity
- **Annual Use Phase + Maintenance quantities:** Modelled with `scope="stock"` — quantities represent per-vehicle-year of operation
- **NMC622 proxy:** Cathode modelled as NMC811 (closest available in ecoinvent)
- **NMC532 proxy:** Cathode modelled as NMC111 (closest available)
- **Transmission:** Decomposed to steel + aluminium (no dedicated ecoinvent transmission activity)
- **Lead-acid starter battery:** Proxy via stationary variant (ecoinvent)
- **PVDF binder:** Proxy via tetrafluoroethylene (ecoinvent)
- **Fuel cell:** Decomposed into materials (ecoinvent FC activities are for stationary CHP, not automotive)

