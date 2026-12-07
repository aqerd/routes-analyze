import json
import zipfile
from pathlib import Path

import pytest


@pytest.fixture
def raw_response():
    archive = (
        Path(__file__).parents[1]
        / "docs/superpowers/specs/ekaterinburg-api-snapshots.zip"
    )

    def load(name):
        with zipfile.ZipFile(archive) as bundle:
            return json.loads(bundle.read("responses/" + name + "-response.json"))

    return load
