# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# © Copyright 2026 Technical University of Denmark
# Lead developer: Leonardo Ferhati

from fastapi import APIRouter

from mapper.api.activities import router as activities_router
from mapper.api.authored import router as authored_router
from mapper.api.biosphere_flows import router as biosphere_flows_router
from mapper.api.aesa import router as aesa_router
from mapper.api.bom import router as bom_router
from mapper.api.databases import router as databases_router
from mapper.api.brightway_status import router as brightway_status_router
from mapper.api.demo import router as demo_router
from mapper.api.ecoinvent import router as ecoinvent_router
from mapper.api.impact import router as impact_router
from mapper.api.lcia_methods import router as lcia_methods_router
from mapper.api.lca import router as lca_router
from mapper.api.monte_carlo import router as monte_carlo_router
from mapper.api.dsm import router as dsm_router
from mapper.api.parameters import router as parameters_router
from mapper.api.plca import router as plca_router
from mapper.api.project_settings import router as project_settings_router
from mapper.api.subsystems import router as subsystems_router
from mapper.api.system import router as system_router
from mapper.api.tasks import router as tasks_router

router = APIRouter()
router.include_router(databases_router)
router.include_router(brightway_status_router)
router.include_router(demo_router)
router.include_router(activities_router)
router.include_router(authored_router)
router.include_router(biosphere_flows_router)
router.include_router(ecoinvent_router)
router.include_router(lca_router)
router.include_router(monte_carlo_router)
router.include_router(dsm_router)
router.include_router(subsystems_router)
router.include_router(parameters_router)
router.include_router(project_settings_router)
router.include_router(bom_router)
router.include_router(plca_router)
router.include_router(impact_router)
router.include_router(lcia_methods_router)
router.include_router(aesa_router)
router.include_router(system_router)
router.include_router(tasks_router)
