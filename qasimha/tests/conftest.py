import json
import os
import sys

import pytest

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
MODULE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if MODULE_DIR not in sys.path:
    sys.path.insert(0, MODULE_DIR)


def load_fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture
def fixture():
    return load_fixture
