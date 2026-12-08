import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learning_chain import Chain


def test_empty_chain_and_fifo_log(tmp_path):
    chain = Chain(tmp_path, 'witness')
    chain.dir.mkdir()
    chain.log.write_bytes(b'')
    assert chain.verify() == []
    chain.log.unlink()
    os.mkfifo(chain.log)
    with pytest.raises(ValueError, match='invalid chain log'):
        chain.verify()


def test_oversized_chain_rejected(tmp_path, monkeypatch):
    import learning_chain
    chain = Chain(tmp_path, 'witness')
    chain.dir.mkdir()
    chain.log.write_bytes(b'12345')
    monkeypatch.setattr(learning_chain, 'MAX_CHAIN_BYTES', 4)
    with pytest.raises(ValueError, match='invalid chain log'):
        chain.verify()
