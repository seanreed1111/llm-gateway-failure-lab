"""Keeps pytest honest until the first real tests arrive in step 1."""

import gateway


def test_the_package_can_be_imported():
    assert gateway.__doc__
