"""cache_bench.py(캐시 효과 실험)와 svgplot.py의 테스트. 서울시 API는 부르지 않는다."""
import xml.etree.ElementTree as ET

import pytest

import cache_bench
import svgplot


@pytest.fixture(scope="module")
def results():
    return {(r.clients, r.cache, r.together): r for r in cache_bench.simulate((1, 5), minutes=3)}


def test_schedule_polls_every_refresh_interval():
    batches = cache_bench.schedule(clients=3, minutes=1, together=True, seed=1)
    assert [b[0][0] for b in batches] == [0.0, 20.0, 40.0]       # 같은 순간에 세 화면이 한 묶음
    assert all(len(b) == 3 for b in batches)
    spread = cache_bench.schedule(clients=3, minutes=1, together=False, seed=1)
    assert sum(len(b) for b in spread) == 9 and all(len(b) == 1 for b in spread)


def test_without_cache_every_request_calls_seoul(results):
    r = results[(5, False, False)]
    assert r.calls == r.requests and r.errors == 0


def test_with_cache_calls_do_not_grow_with_screens(results):
    one, five = results[(1, True, False)], results[(5, True, False)]
    assert five.requests > 4 * one.requests
    assert five.calls <= 3 * 3 + 1                                 # TTL 20초 → 분당 3번 남짓, 3분
    assert five.errors == 0


def test_screens_asking_at_the_same_moment_share_one_call(results):
    r = results[(5, True, True)]
    assert r.calls == r.requests // 5                               # 묶음마다 서울시는 한 번


def test_report_and_chart(results):
    rows = list(results.values())
    text = cache_bench.sim_report(rows, ttl=20, image="x.svg")
    assert "| 5 | 캐시 끔 |" in text and "![캐시 효과](x.svg)" in text
    ET.fromstring(cache_bench.sim_chart(rows, ttl=20))              # 올바른 SVG(XML)


def test_histogram_puts_large_values_in_last_bin():
    svg = svgplot.histogram([1, 2, 2, 50], bin_width=5, x_max=10, title="t", subtitle="s",
                            x_label="x", marker=2, marker_label="중앙값 2")
    root = ET.fromstring(svg)
    bars = [e for e in root.iter("{http://www.w3.org/2000/svg}rect") if e.find("{http://www.w3.org/2000/svg}title") is not None]
    assert [b.find("{http://www.w3.org/2000/svg}title").text for b in bars] == ["0~: 3", "5~: 0", "10~: 1"]
    assert "중앙값 2" in svg
