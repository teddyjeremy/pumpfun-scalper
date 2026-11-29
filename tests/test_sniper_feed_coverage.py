from pumpbot.sniper_feed_coverage import FeedCoverage

def test_cross_provider_signature_reconciliation():
    c = FeedCoverage()
    assert c.observe("provider-a", "sig1", 10, 2)["status"] == "first_observation"
    r = c.observe("provider-b", "sig1", 10, 2)
    assert r["status"] == "cross_provider_match"
    assert r["providers_seen"] == ["provider-a", "provider-b"]
    assert c.report()["cross_provider_matches"] == 1

def test_same_provider_repeat_and_slot_range():
    c = FeedCoverage()
    c.observe("provider-a", "sig1", 12)
    assert c.observe("provider-a", "sig1", 11)["status"] == "duplicate_same_provider"
    c.observe("provider-a", "sig2", 15)
    report = c.report()
    assert report["endpoint_slot_ranges"]["provider-a"]["min_slot"] == 11
    assert report["endpoint_slot_ranges"]["provider-a"]["max_slot"] == 15

def test_bounded_signature_retention_and_no_completeness_claim():
    c = FeedCoverage(capacity=1)
    c.observe("a", "one", 1)
    c.observe("a", "two", 2)
    r = c.report()
    assert r["retained_signatures"] == 1 and r["evicted_signatures"] == 1
    assert r["completeness_claim"] is False

def test_missing_identity_is_not_counted():
    c = FeedCoverage()
    assert c.observe("", "s", 1)["status"] == "untracked"
    assert c.observe("a", "", 1)["status"] == "untracked"
