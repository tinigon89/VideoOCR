import pytest


@pytest.fixture(autouse=True)
def no_real_player(request, monkeypatch):
    """Test dựng cửa sổ thì đừng mở mpv thật với mấy file video giả.

    Test nào cần trình phát thật thì đánh dấu @pytest.mark.real_player.
    """
    if request.node.get_closest_marker("real_player") is None:
        monkeypatch.setattr("videoocr.player.available", lambda: False)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_player: dùng libmpv thật nếu máy có")
    config.addinivalue_line("markers", "real_speakers: dùng pyannote thật nếu máy có")
