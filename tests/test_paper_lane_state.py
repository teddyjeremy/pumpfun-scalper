from pumpbot.paper_lane_state import PaperLaneStateStore, snapshot_lane, restore_lane
import pytest

class DummyLane:
    def __init__(self):
        self.pending={"mint":{"signal":1}}
        self.position={"mint":"abc"}
        self.locked_wallets={"wallet-a","wallet-b"}
        self.used_mints={"abc"}

def test_atomic_snapshot_roundtrip_and_lane_restore(tmp_path):
    path=tmp_path/"state.json"
    store=PaperLaneStateStore(str(path))
    lane=DummyLane()
    store.save({"lane":snapshot_lane(lane),"wallet":2.5})
    loaded=store.load()
    assert loaded["wallet"]==2.5
    restored=DummyLane()
    restore_lane(restored,loaded["lane"])
    assert restored.pending==lane.pending
    assert restored.position==lane.position
    assert restored.locked_wallets==lane.locked_wallets
    assert restored.used_mints==lane.used_mints

def test_snapshot_corruption_fails_closed(tmp_path):
    path=tmp_path/"state.json"
    path.write_text('{bad json')
    with pytest.raises(RuntimeError): PaperLaneStateStore(str(path)).load()

def test_lane_restore_rejects_unknown_fields():
    with pytest.raises(ValueError): restore_lane(DummyLane(),{"unknown":1})
