"""Tests of the AudioControl client against a small local HTTP server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from nowplaying_sdl.audiocontrol import AudioControlClient

SONG = {"artist": "Artist", "title": "Title", "album": "Album",
        "duration": 200, "coverart_url": "http://cover/1.jpg"}


class Server:
    """Answers from `replies` ("METHOD /path" -> body or status code)."""

    def __init__(self):
        self.replies = {}
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                request = f"{self.command} {self.path}"
                outer.requests.append((request, body))
                reply = outer.replies.get(request.split("?")[0], 404)
                status = reply if isinstance(reply, int) else 200
                data = b"" if isinstance(reply, int) else (
                    reply if isinstance(reply, bytes) else json.dumps(reply).encode())
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/api"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def paths(self):
        return [request for request, _ in self.requests]


@pytest.fixture
def server():
    server = Server()
    yield server
    server.httpd.shutdown()
    server.httpd.server_close()


@pytest.fixture
def client(server):
    return AudioControlClient(server.url + "/")


def test_reads_the_song_and_the_active_player(server, client):
    server.replies["GET /api/now-playing"] = {
        "state": "playing", "position": 12, "song": SONG}
    server.replies["GET /api/players"] = {"players": [
        {"name": "mpd", "state": "stopped"}, {"name": "spotify", "state": "playing"}]}
    server.replies["GET /api/favourites/is_favourite"] = {"Ok": {"is_favourite": True}}
    assert client.format_now_playing(client.fetch_now_playing()) == {
        "artist": "Artist", "title": "Title", "album": "Album",
        "cover_url": "http://cover/1.jpg", "state": "playing", "position": 12,
        "duration": 200, "player_name": "spotify", "is_favorite": True}
    assert client.is_connected()


@pytest.mark.parametrize("state", ["stopped", "paused", "Stopped"])
def test_shows_no_song_when_nothing_plays(client, state):
    data = client.format_now_playing({"state": state, "song": SONG})
    assert (data["artist"], data["title"], data["cover_url"]) == ("", "", None)


def test_survives_a_missing_song(client):
    assert client.format_now_playing({"state": "playing", "song": None})["title"] == ""


@pytest.mark.parametrize("field", ["coverart_url", "cover_art_url", "coverUrl", "artUrl"])
def test_knows_all_names_of_the_cover_field(client, field):
    data = client.format_now_playing({"state": "playing", "song": {field: "x"}})
    assert data["cover_url"] == "x"


@pytest.mark.parametrize("reply", [500, b"not json"])
def test_reports_a_broken_answer(server, client, reply):
    server.replies["GET /api/now-playing"] = reply
    data = client.format_now_playing(client.fetch_now_playing())
    assert data["state"] == "error" and data["error"]
    assert not client.is_connected()


def test_reports_an_unreachable_server():
    client = AudioControlClient("http://127.0.0.1:1/api")
    assert client.format_now_playing(client.fetch_now_playing())["state"] == "error"


@pytest.mark.parametrize("method, command", [
    ("play", "play"), ("pause", "pause"), ("play_pause", "playpause"),
    ("next_track", "next"), ("previous_track", "previous")])
def test_sends_player_commands(server, client, method, command):
    server.replies[f"POST /api/player/active/command/{command}"] = {"success": True}
    assert getattr(client, method)()
    server.replies[f"POST /api/player/mpd/command/{command}"] = {"success": False}
    assert not getattr(client, method)("mpd")


def test_sets_the_volume(server, client):
    server.replies["POST /api/volume/set"] = {"success": True}
    assert client.set_volume(30)
    assert server.requests == [("POST /api/volume/set", {"percentage": 30})]


@pytest.mark.parametrize("volume", [-1, 101])
def test_refuses_a_volume_out_of_range(server, client, volume):
    assert not client.set_volume(volume)
    assert server.requests == []


def test_volume_is_none_without_volume_control(server, client):
    server.replies["GET /api/volume/state"] = 503
    assert client.get_volume() is None


@pytest.mark.parametrize("reply, supported", [
    ({"enabled_count": 1}, True), ({"enabled_count": 0}, False), (404, False)])
def test_finds_out_whether_favourites_work(server, client, reply, supported):
    server.replies["GET /api/favourites/providers"] = reply
    assert client.check_favorites_support() is supported
    assert client.favorites_supported is supported


def test_asks_for_favourites_only_when_they_work(server, client):
    client.favorites_supported = False
    assert not client.is_favorite("Title", "Artist")
    assert not client.add_favorite("Title", "Artist")
    assert server.requests == []


def test_toggles_a_favourite(server, client):
    server.replies["GET /api/favourites/is_favourite"] = {"Ok": {"is_favourite": False}}
    server.replies["POST /api/favourites/add"] = {}
    server.replies["POST /api/favourites/remove"] = {}
    assert client.toggle_favorite("A & B", "Artist", "Album") is True
    assert server.requests[-1] == ("POST /api/favourites/add", {
        "title": "A & B", "artist": "Artist", "album": "Album"})
    assert server.paths()[0].endswith("?artist=Artist&title=A+%26+B")
    server.replies["GET /api/favourites/is_favourite"] = {"Ok": {"is_favourite": True}}
    assert client.toggle_favorite("A & B", "Artist") is False
    assert server.paths()[-1] == "POST /api/favourites/remove"


def test_stop_playback_stops_the_player(server, client):
    server.replies["POST /api/player/active/command/stop"] = {"success": True}
    assert client.stop_playback()
    assert server.paths()[-1] == "POST /api/player/active/command/stop"


def test_ending_the_client_does_not_stop_the_music(server, client):
    server.replies["GET /api/now-playing"] = {"state": "playing", "song": SONG}
    client.update_interval = 0.01
    client.start()
    try:
        client.stop()
        assert not [path for path in server.paths() if "/command/" in path]
        assert not client.thread.is_alive()
    finally:
        client.running = False
        client.thread.join(timeout=5)
