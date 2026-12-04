import pytest


@pytest.fixture(autouse=True)
def _forget_signal_checks():
    """신호 시간표 확인 결과(signal_clock의 메모리)가 테스트 사이에 남지 않게 한다."""
    import signal_clock
    if signal_clock._signals is not None:
        signal_clock._signals.checks.clear()
    yield
    if signal_clock._signals is not None:
        signal_clock._signals.checks.clear()
