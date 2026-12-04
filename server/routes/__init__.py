"""HTTP layer only: parse/validate, delegate to server modules, shape responses."""

from .hub import router as hub_router
from .jobs import router as jobs_router
from .library import router as library_router
from .misc import router as misc_router
from .serve import router as serve_router

all_routers = [library_router, hub_router, jobs_router, serve_router, misc_router]
