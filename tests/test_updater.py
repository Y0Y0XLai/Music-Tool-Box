"""Tests for FluxDown-inspired GitHub Releases updater and Windows self-update staging."""

from __future__ import annotations

import hashlib
import sys
import time
import tomllib
import zipfile
from pathlib import Path

import httpx
import pytest

import music_toolbox
from music_toolbox.updater import (
    APP_VERSION,
    DEFAULT_GITHUB_REPO,
    ReleaseInfo,
    build_windows_restart_script,
    check_for_updates,
    detect_github_repo,
    download_update_asset,
    install_update_and_restart,
    is_newer_version,
    launch_windows_update_helper,
    normalize_github_repo,
    resolve_update_repo,
)


def test_version_comparison_and_git_remote_detection(tmp_path: Path) -> None:
    assert is_newer_version("0.2.0", "0.1.0") is True
    assert is_newer_version("v1.0.0", "0.9.9") is True
    assert is_newer_version("0.1.0", "0.1.0") is False
    assert is_newer_version("0.1.0-rc.1", "0.1.0") is False
    assert is_newer_version("0.1.0", "0.1.0-rc.1") is True

    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text(
        '[remote "origin"]\n\turl = https://github.com/octocat/music-toolbox.git\n',
        encoding="utf-8",
    )
    assert detect_github_repo(tmp_path) == "octocat/music-toolbox"


def test_check_download_sha256_and_staging_script(tmp_path: Path) -> None:
    zip_path = tmp_path / "src.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("MusicToolbox/MusicToolbox.exe", b"FAKE_EXE_PAYLOAD")
        zf.writestr("MusicToolbox/CHANGELOG.md", b"# v0.2.0")
    pkg_bytes = zip_path.read_bytes()
    pkg_sha = hashlib.sha256(pkg_bytes).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/releases/latest"):
            return httpx.Response(
                200,
                json={
                    "tag_name": "v0.2.0",
                    "name": "Music Toolbox v0.2.0",
                    "body": "- OLED 純黑主題\n- 獨立封面與歌詞下載",
                    "html_url": "https://github.com/octocat/music-toolbox/releases/tag/v0.2.0",
                    "assets": [
                        {
                            "name": "MusicToolbox-v0.2.0-win64-portable.zip",
                            "browser_download_url": "https://downloads.invalid/app.zip",
                            "size": len(pkg_bytes),
                        },
                        {
                            "name": "MusicToolbox-v0.2.0-win64-portable.zip.sha256",
                            "browser_download_url": "https://downloads.invalid/app.zip.sha256",
                            "size": 72,
                        },
                    ],
                },
            )
        if url == "https://downloads.invalid/app.zip":
            return httpx.Response(200, content=pkg_bytes, headers={"Content-Length": str(len(pkg_bytes))})
        if url == "https://downloads.invalid/app.zip.sha256":
            return httpx.Response(200, text=f"{pkg_sha}  MusicToolbox-v0.2.0-win64-portable.zip\n")
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        has_upd, rel, msg = check_for_updates("octocat/music-toolbox", current_version="0.1.0", client=client)
        assert has_upd is True
        assert rel is not None and rel.version == "0.2.0"
        assert "0.2.0" in msg

        dl_path = download_update_asset(rel, tmp_path / "dl", client=client)
        assert dl_path.is_file()
        assert dl_path.read_bytes() == pkg_bytes

        # Tampered checksum raises and removes bad file
        bad_rel = ReleaseInfo(
            version="0.2.0",
            tag_name="v0.2.0",
            title="Tampered",
            body="",
            html_url="",
            asset_name="tampered.zip",
            asset_url="https://downloads.invalid/app.zip",
            asset_size=len(pkg_bytes),
            sha256_url="",
        )
        # Re-use direct sha mismatch transport
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, text="0" * 64)
                if str(req.url).endswith(".sha256")
                else httpx.Response(200, content=pkg_bytes)
            )
        ) as bad_client:
            bad_rel.sha256_url = "https://downloads.invalid/bad.sha256"
            with pytest.raises(ValueError, match="SHA-256"):
                download_update_asset(bad_rel, tmp_path / "dl_bad", client=bad_client)
            assert not (tmp_path / "dl_bad" / "tampered.zip").exists()

    app_root = tmp_path / "installed_app"
    app_root.mkdir()
    script_path = install_update_and_restart(
        dl_path,
        app_root=app_root,
        is_frozen=True,
        launch_helper=False,
        staging_base=tmp_path,
    )
    assert script_path.is_file()
    script_txt = script_path.read_text(encoding="utf-8-sig")
    assert "MusicToolbox.exe" in script_txt
    assert "'settings.json'" in script_txt
    assert "'output'" in script_txt
    assert "CreateNoWindow = $true" in script_txt


def test_version_single_source_repo_resolution_and_rate_limit(tmp_path: Path) -> None:
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    pyproject_ver = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"]["version"]
    assert APP_VERSION == music_toolbox.__version__ == pyproject_ver

    assert DEFAULT_GITHUB_REPO == "Y0Y0XLai/Music-Toolbox"
    assert normalize_github_repo("HTTPS://GITHUB.COM/Y0Y0XLai/Music-Toolbox.git") == "Y0Y0XLai/Music-Toolbox"
    assert normalize_github_repo("git@github.com:Y0Y0XLai/Music-Toolbox.git") == "Y0Y0XLai/Music-Toolbox"
    assert normalize_github_repo("not-a-valid-repo") == ""

    empty_root = tmp_path / "frozen_portable"
    empty_root.mkdir()
    assert resolve_update_repo("", empty_root) == DEFAULT_GITHUB_REPO
    assert resolve_update_repo("https://github.com/custom/fork.git", empty_root) == "custom/fork"

    git_root = tmp_path / "cloned_fork"
    (git_root / ".git").mkdir(parents=True)
    (git_root / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = git@github.com:someone/forked-mtb.git\n',
        encoding="utf-8",
    )
    assert resolve_update_repo("", git_root) == "someone/forked-mtb"

    with httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(403))) as rl_client:
        has_upd, rel, msg = check_for_updates(DEFAULT_GITHUB_REPO, client=rl_client)
        assert has_upd is False
        assert rel is None
        assert "受限" in msg


def test_source_mode_rejects_frozen_binary_zip(tmp_path: Path) -> None:
    pkg = tmp_path / "portable.zip"
    with zipfile.ZipFile(pkg, "w") as zf:
        zf.writestr("MusicToolbox/MusicToolbox.exe", b"BINARY")
        zf.writestr("MusicToolbox/_internal/python312.dll", b"DLL")

    with pytest.raises(ValueError, match="git pull"):
        install_update_and_restart(
            pkg,
            app_root=tmp_path / "repo",
            is_frozen=False,
            launch_helper=False,
            staging_base=tmp_path,
        )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell swap test")
def test_windows_restart_script_replaces_internal_dir_without_nesting(tmp_path: Path) -> None:
    app_root = tmp_path / "app"
    (app_root / "_internal").mkdir(parents=True)
    (app_root / "output").mkdir(parents=True)
    (app_root / "MusicToolbox.exe").write_bytes(b"OLD_EXE")
    (app_root / "_internal" / "old.dll").write_bytes(b"OLD_DLL")
    (app_root / "settings.json").write_text('{"keep": true}', encoding="utf-8")
    (app_root / "tasks.json").write_text('[{"id": 1}]', encoding="utf-8")
    (app_root / "output" / "song.flac").write_bytes(b"USER_MUSIC")

    staging_parent = tmp_path / "mtb_update_stage"
    stage_root = staging_parent / "extract" / "MusicToolbox"
    (stage_root / "_internal").mkdir(parents=True)
    (stage_root / "MusicToolbox.exe").write_bytes(b"NEW_EXE")
    (stage_root / "_internal" / "new.dll").write_bytes(b"NEW_DLL")
    (stage_root / "LICENSE").write_bytes(b"GPL3")
    (stage_root / "settings.json").write_text('{"overwrite": "must_not_happen"}', encoding="utf-8")

    relaunch_marker = tmp_path / "relaunch_ok.txt"
    script_text = build_windows_restart_script(
        stage_root,
        app_root,
        pid=99999999,
        relaunch_exe=Path(sys.executable),
        relaunch_args=[
            "-c",
            f"\"import pathlib; pathlib.Path(r'{relaunch_marker}').write_text('RELAUNCHED', encoding='utf-8')\"",
        ],
        cleanup_dir=staging_parent,
    )
    script_path = staging_parent / "apply.ps1"
    script_path.write_text(script_text, encoding="utf-8-sig")

    # Exercise the exact production launcher (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP + DEVNULL + parent cwd)
    proc = launch_windows_update_helper(script_path, cwd=tmp_path)
    assert proc.wait(timeout=20) == 0

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not relaunch_marker.is_file():
        time.sleep(0.05)

    assert relaunch_marker.is_file()
    assert relaunch_marker.read_text(encoding="utf-8") == "RELAUNCHED"
    assert (app_root / "MusicToolbox.exe").read_bytes() == b"NEW_EXE"
    assert (app_root / "_internal" / "new.dll").read_bytes() == b"NEW_DLL"
    assert not (app_root / "_internal" / "old.dll").exists()
    assert not (app_root / "_internal" / "_internal").exists()
    assert not (app_root / "_internal.__mtb_old").exists()
    assert (app_root / "LICENSE").read_bytes() == b"GPL3"
    assert (app_root / "settings.json").read_text(encoding="utf-8") == '{"keep": true}'
    assert (app_root / "tasks.json").read_text(encoding="utf-8") == '[{"id": 1}]'
    assert (app_root / "output" / "song.flac").read_bytes() == b"USER_MUSIC"
    assert not staging_parent.exists()
