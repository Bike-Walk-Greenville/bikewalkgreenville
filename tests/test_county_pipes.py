"""County pipes must not pile up shuffled copies of a combined index."""
import pathlib

import pytest
import yaml

COUNTY = pathlib.Path(__file__).parent.parent / 'projects' / 'county.yaml'
PIPES = [
    pipe for pipe in yaml.safe_load(COUNTY.read_text())['pipes']
    # Dropped and recreated every 12 hours, so copies cannot pile up.
    if pipe.get('location') != 'BND_MUNICIPAL'
]


@pytest.mark.parametrize('pipe', PIPES, ids=lambda p: p['parameters']['target'])
def test_at_most_one_key_column(pipe):
    columns = pipe['parameters'].get('columns') or {}
    assert len(columns) <= 1, "List lookup columns under `indices`, not `columns`."
