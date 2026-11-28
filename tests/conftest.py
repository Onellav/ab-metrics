import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.schema import CreateSchema, DropSchema

from ab_metrics.api import create_app
from ab_metrics.database import make_engine
from ab_metrics.schema import metadata


@pytest.fixture
def database(tmp_path):
    test_url = os.getenv("TEST_DATABASE_URL")
    if not test_url:
        engine = make_engine(f"sqlite:///{tmp_path / 'test.sqlite3'}")
        try:
            metadata.create_all(engine)
            yield engine
        finally:
            engine.dispose()
        return

    engine = make_engine(test_url)
    namespace = f"test_{uuid4().hex}"
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(namespace))
        try:
            isolated = engine.execution_options(schema_translate_map={None: namespace})
            metadata.create_all(isolated)
            yield isolated
        finally:
            with engine.begin() as connection:
                connection.execute(DropSchema(namespace, cascade=True))
    finally:
        engine.dispose()


@pytest.fixture
def client(database):
    with TestClient(create_app(database)) as http:
        yield http
