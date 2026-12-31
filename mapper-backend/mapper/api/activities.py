# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati


from fastapi import APIRouter, HTTPException, Query, Response
from starlette.concurrency import run_in_threadpool

from mapper.core.bw2_wrapper import (
    build_selection_csv,
    build_selection_xlsx,
    get_activities,
    get_activities_export_details,
    get_activity_detail,
    get_distinct_values,
    get_methods,
    search_all_activities,
)
from mapper.models.schemas import (
    ActivityDetail,
    ActivityDistinctValues,
    ActivityExportDetail,
    ActivityExportRequest,
    ActivityExportSelectionRequest,
    ActivityPage,
    ActivitySummary,
    MethodFamily,
)

from mapper.models.limit_schemas import KnownLimit

from mapper.api.cohort_export import download_response, excel_response_from_bytes
from mapper.core import export_names as en
from mapper.core import known_limits


router = APIRouter()

# Every route here reads the project's SQLite database. They keep ``async def``
# but run the read in the threadpool: on the event loop, a read that waits for
# a Brightway write (busy timeout) froze every other request, the status poll
# included (#297 UI check: about 60 s).


@router.get("/activities/search-all", response_model=list[ActivitySummary])
async def search_all(
    search: str = "",
    limit: int = 50,
    technosphere_only: bool = False,
) -> list[ActivitySummary]:
    """Search across all databases in the current project."""
    try:
        items = await run_in_threadpool(search_all_activities, search, limit=limit, technosphere_only=technosphere_only)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return [ActivitySummary(**a) for a in items]


# NOTE: /activities/{db}/distinct-values has 3 segments, so it doesn't collide
# with /activities/{db} (2 segments) — FastAPI routes by segment count first.
@router.get("/activities/{database_name}/distinct-values", response_model=ActivityDistinctValues)
async def list_distinct_values(database_name: str) -> ActivityDistinctValues:
    try:
        values = await run_in_threadpool(get_distinct_values, database_name)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return ActivityDistinctValues(**values)


@router.get("/activities/{database_name}", response_model=ActivityPage)
async def list_activities(
    database_name: str,
    offset: int = 0,
    limit: int = 50,
    search: str | None = None,
    locations: list[str] | None = Query(default=None),
    units: list[str] | None = Query(default=None),
    sort_by: str = "name_asc",
) -> ActivityPage:
    try:
        items, total = await run_in_threadpool(
            get_activities,
            database_name,
            offset=offset,
            limit=limit,
            search=search,
            locations=locations,
            units=units,
            sort_by=sort_by,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return ActivityPage(
        items=[ActivitySummary(**a) for a in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/activities/{database_name}/export-details",
    response_model=list[ActivityExportDetail],
)
async def export_details(
    database_name: str, payload: ActivityExportRequest
) -> list[ActivityExportDetail]:
    try:
        rows = await run_in_threadpool(get_activities_export_details, database_name, payload.codes)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return [ActivityExportDetail(**r) for r in rows]


@router.post("/activities/{database_name}/export-selection")
async def export_selection(
    database_name: str, payload: ActivityExportSelectionRequest
) -> Response:
    fmt = (payload.format or "xlsx").lower()
    if fmt not in ("csv", "xlsx"):
        raise HTTPException(status_code=400, detail="format must be 'csv' or 'xlsx'")
    try:
        rows = await run_in_threadpool(get_activities_export_details, database_name, payload.codes)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    filename = en.export_name("Activities", database_name, ext=fmt, fallback="database")

    if fmt == "xlsx":
        # Shared exit: a demo export gets the in-workbook warning and the
        # DEMO_ filename prefix like every other workbook.
        return excel_response_from_bytes(build_selection_xlsx(rows), filename, kind="data")

    # CSV gets the filename prefix but NOT an in-file warning row: this file is
    # re-importable and a banner line would occupy the header row and break
    # parsing. In a demo project the activity names it contains already carry
    # the "(FICTIONAL DATA)" suffix.
    return download_response(
        build_selection_csv(rows), filename, media_type="text/csv; charset=utf-8",
    )


@router.get("/activities/detail/{database_name}/{code}", response_model=ActivityDetail)
async def get_activity(database_name: str, code: str) -> ActivityDetail:
    try:
        detail = await run_in_threadpool(get_activity_detail, database_name, code)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))
    return ActivityDetail(**detail)


@router.get("/methods", response_model=list[MethodFamily])
async def list_methods() -> list[MethodFamily]:
    return [MethodFamily(**f) for f in await run_in_threadpool(get_methods)]


@router.get("/methods/known-limits", response_model=list[KnownLimit])
async def list_known_limits() -> list[KnownLimit]:
    """The notices of the open project, with every affected method. Separate from
    ``/methods`` so the picker never waits for it; cached per project."""
    return await run_in_threadpool(known_limits.limits_for)
