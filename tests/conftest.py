import pytest


def _no_systemctl(*args, **kwargs):
    raise FileNotFoundError("systemctl (disabled in tests)")


@pytest.fixture(autouse=True)
def _no_systemd_service(monkeypatch):
    """Web tests must not depend on the systemd units of the test machine."""
    try:
        from firestation_gateway.web import service
    except ImportError:  # extra 'web' not installed
        return
    monkeypatch.setattr(service.ServiceControl, "_systemctl", _no_systemctl)
