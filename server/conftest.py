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


@pytest.fixture(autouse=True)
def _no_learned_signals(monkeypatch, tmp_path):
    """직접 재서 배운 신호(signal_taps)는 테스트가 따로 주지 않으면 없다 (deploy-data의 파일을 읽지 않는다)."""
    import signal_taps
    monkeypatch.setenv("SIGNAL_TAPS", str(tmp_path / "no_signal_taps.json"))
    signal_taps.reset()
    yield
    signal_taps.reset()
