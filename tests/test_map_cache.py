"""The saved map layers and routing graph: `plugins/map-layers.py`."""

import gzip
import importlib.util
import os
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PLUGIN = Path(__file__).parent.parent / 'plugins' / 'map-layers.py'
OLD = 10 * 24 * 60 * 60


class FakeProcess:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


@pytest.fixture
def ml(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('bwg_map_layers_cache', PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_output_dir', lambda: tmp_path)
    monkeypatch.setattr(module, '_community_rows', lambda: [])
    monkeypatch.setattr(module, 'MAP_CACHE_WAIT_SECONDS', 0.6)
    module.started = []

    def popen(command, **kwargs):
        module.started.append(command)
        return FakeProcess()

    monkeypatch.setattr('subprocess.Popen', popen)
    return module


@pytest.fixture
def client(ml, monkeypatch):
    monkeypatch.setattr(ml, '_get_route_graph', lambda: {'nodes': {}, 'adj': {}})
    monkeypatch.setattr(ml, '_get_transit_data', lambda: {})
    app = FastAPI()
    ml.init_app(app)
    return TestClient(app)


def _graph(ml, age=0):
    return {'epoch': time.time() - age, 'nodes': {(1, 1): (34.85, -82.4)}, 'adj': {(1, 1): []}}


def _write_layer(ml, body=b'{"type":"FeatureCollection","features":[]}', age=0):
    path = ml._layer_cache_path('sidewalks')
    ml._write_atomic(path, gzip.compress(body))
    os.utime(path, (time.time() - age,) * 2)


def test_retries_of_an_unbuilt_layer_share_one_build(ml, client, monkeypatch):
    def fail(*a, **k):
        raise AssertionError('built inside the API process')
    monkeypatch.setattr(ml, '_build_layer_geojson', fail)
    codes = []
    threads = [
        threading.Thread(target=lambda: codes.append(
            client.get('/map-layers/sidewalks.geojson').status_code))
        for _ in range(10)
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert codes == [503] * 10
    assert len(ml.started) == 1
    assert ml.started[0][-3:] == ['refresh', 'map', 'layers']


def test_old_layer_is_served_while_it_refreshes(ml, client):
    _write_layer(ml, age=OLD)
    r = client.get('/map-layers/sidewalks.geojson')
    assert r.status_code == 200 and r.json()['features'] == []
    assert len(ml.started) == 1


def test_fresh_layer_needs_no_refresh_and_revalidates(ml, client):
    _write_layer(ml)
    r = client.get('/map-layers/sidewalks.geojson')
    assert r.headers['content-encoding'] == 'gzip'
    again = client.get('/map-layers/sidewalks.geojson', headers={'If-None-Match': r.headers['etag']})
    assert again.status_code == 304 and not again.content
    plain = client.get('/map-layers/sidewalks.geojson', headers={'Accept-Encoding': 'identity'})
    assert 'content-encoding' not in plain.headers and plain.json() == r.json()
    assert ml.started == []


def test_failed_refresh_is_not_retried_immediately(ml):
    assert ml._request_map_refresh('layers')
    ml._REFRESHES['layers']['process'].code = 1
    assert not ml._request_map_refresh('layers')
    assert not ml._request_map_refresh('layers')
    assert len(ml.started) == 1


def test_expired_graph_still_routes_and_is_rebuilt_behind_the_scenes(ml):
    ml._save_route_graph(_graph(ml, age=OLD), ())
    assert ml._get_route_graph()['nodes']
    deadline = time.time() + 5
    while not ml.started and time.time() < deadline:
        time.sleep(0.05)
    assert [c[-1] for c in ml.started] == ['routing']


def test_newer_saved_graph_is_picked_up(ml):
    ml._save_route_graph(_graph(ml), ())
    first = ml._get_route_graph()
    time.sleep(0.02)
    ml._save_route_graph(_graph(ml), ())
    ml._check_route_graph()
    assert ml._get_route_graph()['stamp'] != first['stamp']
    assert ml.started == []


def test_missing_graph_says_warming_up_within_the_wait(ml):
    start = time.time()
    with pytest.raises(ValueError, match='warming up'):
        ml._get_route_graph()
    assert time.time() - start < 3
    assert len(ml.started) == 1


def test_community_edit_makes_the_graph_out_of_date(ml, monkeypatch):
    ml._save_route_graph(_graph(ml), ())
    assert ml._route_graph_is_current()
    monkeypatch.setattr(ml, '_community_rows', lambda: [{'id': 'new'}])
    assert not ml._route_graph_is_current()


def test_only_one_older_graph_is_kept(ml, tmp_path):
    for i in range(4):
        old = tmp_path / f'router-{i}.pickle'
        old.write_bytes(b'x')
        os.utime(old, (1000 + i, 1000 + i))
    ml._save_route_graph(_graph(ml), ())
    assert sorted(f.name for f in tmp_path.glob('router-*.pickle')) == sorted(
        ['router-3.pickle', ml._graph_cache_path().name])


def test_refresh_action_skips_current_files_and_reports_failures(ml, monkeypatch):
    monkeypatch.setattr(ml, '_yield_to_the_api', lambda: None)
    built = []
    monkeypatch.setattr(ml, '_cached_layer_ids', lambda: ['sidewalks', 'srt'])

    def build(layer_id, debug=False):
        built.append(layer_id)
        if layer_id == 'srt':
            raise RuntimeError('boom')
        return '{}'
    monkeypatch.setattr(ml, '_build_layer_geojson', build)
    ok, msg = ml.refresh_map(['layers'])
    assert not ok and 'srt: boom' in msg
    ml.refresh_map(['layers'])
    assert built == ['sidewalks', 'srt', 'srt']
    ml.refresh_map(['layers'], force=True)
    assert built[3:] == ['sidewalks', 'srt']
    assert not ml.refresh_map(['nonsense'])[0]
