from deerflow_extension_opendockit import install


def test_starter_installs_without_contributions():
    assert install(object(), {}) is None
