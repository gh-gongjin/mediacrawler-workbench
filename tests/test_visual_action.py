from api.services import visual_action as va


def test_bucket_motion_aggregates_per_second():
    samples = [(0.1, 0.1), (0.6, 0.3), (1.2, 0.5), (1.7, 0.7)]
    assert va.bucket_motion(samples) == [(0.0, 0.2), (1.0, 0.6)]


def test_window_features_motion_and_cut_rate():
    motion = [(second, 0.2) for second in range(30)]
    for second in range(10, 20):
        motion[second] = (second, 0.9)
    cuts = [11, 13, 15, 17]
    row = va.window_features(motion, cuts, 10, 20)
    assert row["motion"] > 0.8
    assert row["cut_rate"] == 4.0
    assert row["score"] > 0.8


def test_best_window_start_prefers_high_motion():
    motion = [(second, 0.05) for second in range(60)]
    for second in range(30, 50):
        motion[second] = (second, 1.0)
    start = va.best_window_start(motion, [], 0, 60, 20)
    assert start >= 25
    assert start <= 40


def test_normalize_motion_avoids_quiet_film_noise():
    assert va.normalize_motion([(0, 0.001), (1, 0.002)]) == [(0, 0.0), (1, 0.0)]
