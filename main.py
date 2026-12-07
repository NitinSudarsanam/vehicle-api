from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

import routes
import services
from database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create the database table on startup."""
    init_db()
    yield


app = FastAPI(title="Vehicle API", lifespan=lifespan)
app.include_router(routes.router)
app.add_exception_handler(RequestValidationError, routes.validation_error_handler)
app.add_exception_handler(services.ServiceError, routes.service_error_handler)
app.add_exception_handler(HTTPException, routes.http_error_handler)
app.add_exception_handler(Exception, routes.server_error_handler)
