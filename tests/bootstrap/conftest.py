"""Controlled repository targets for bootstrap tests, never a user's credentials."""

import pytest


@pytest.fixture(params=["test-org/project-one", "another-org/project-two"])
def github_repository(request):
    return request.param
