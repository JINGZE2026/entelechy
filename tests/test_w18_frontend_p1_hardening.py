"""W18 frontend P1 hardening: structure, streaming perf, test/lint tooling, small fixes."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "client"
SRC = CLIENT / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestStructure:
    def test_replay_helpers_extracted_and_app_uses_lazy_panels(self):
        assert (SRC / "lib" / "id.ts").is_file()
        replay = _read(SRC / "lib" / "replay.ts")
        assert "export function turnsFromRuns" in replay
        assert "export function replayApprovalStatus" in replay
        app = _read(SRC / "App.tsx")
        assert 'from "./lib/replay"' in app
        assert 'from "./lib/id"' in app
        assert "function uuid(" not in app
        for name in (
            "SettingsPanel",
            "AutomationsPanel",
            "SkillsPanel",
            "GatewayPanel",
            "EvolutionPanel",
            "TaskCenterPanel",
        ):
            assert f'lazy(() => import("./components/{name}"))' in app, name
        assert "Suspense" in app and "view-loading" in app
        # 1.15.0：代码工作台 / 文件浏览面板已移除
        for gone in ("CodePanel", "FileBrowser"):
            assert f'lazy(() => import("./components/{gone}"))' not in app, gone

    def test_app_version_is_injected_from_package_json(self):
        vite = _read(CLIENT / "vite.config.ts")
        assert "__APP_VERSION__: JSON.stringify(pkg.version)" in vite
        app = _read(SRC / "App.tsx")
        update = _read(SRC / "hooks" / "useUpdateCheck.ts")
        assert "useState<string>(__APP_VERSION__)" in update
        assert 'from "./hooks/useUpdateCheck"' in app
        assert "declare const __APP_VERSION__: string;" in _read(SRC / "vite-env.d.ts")


class TestStreamingPerf:
    def test_sse_events_are_batched_and_messages_memoized(self):
        app = _read(SRC / "App.tsx")
        batch = _read(SRC / "hooks" / "useStreamBatch.ts")
        assert "enqueueStreamEvent" in app and "flushStreamEvents" in app
        assert "useStreamBatch(handleStreamEvent)" in app
        assert "streamRunEvents(runId, afterSeq, enqueueStreamEvent" in app
        assert "onEvent: enqueueStreamEvent" in app
        assert "}, 33);" in batch
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "const Message = memo(function Message(" in chat
        assert "requestAnimationFrame" in chat and "scrollRafRef" in chat


class TestSmallFixes:
    def test_session_title_and_document_title(self):
        app = _read(SRC / "App.tsx")
        assert "activeSession?.title" in app
        assert "sessionTitle={activeSession?.title}" in app
        assert "document.title" in app
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "sessionTitle?: string" in chat
        assert 'const sessionTitleText = (sessionTitle || "").trim() || t("sidebar.newTask");' in chat
        assert "{sessionTitleText}" in chat
        assert "<strong>新工作任务</strong>" not in chat
        assert '<div className="chat__title">新工作任务</div>' not in chat

    def test_theme_update_and_audio_cleanup(self):
        app = _read(SRC / "App.tsx")
        theme_hook = _read(SRC / "hooks" / "useTheme.ts")
        update_hook = _read(SRC / "hooks" / "useUpdateCheck.ts")
        assert "function readStoredTheme()" in theme_hook
        assert 'saved === "dark" ? "dark" : "light"' in theme_hook
        assert 'from "./hooks/useTheme"' in app
        assert "localStorage.getItem(\"entelechy_theme_v2\") as any" not in theme_hook
        assert "8_000" not in update_hook and "controller.abort(), 8000" in update_hook
        assert "checkingUpdate" in update_hook and "检查更新超时" in update_hook
        assert 'from "./hooks/useUpdateCheck"' in app
        panel = _read(SRC / "components" / "SettingsPanel.tsx")
        assert "checkingUpdate?: boolean" in panel
        assert "disabled={p.checkingUpdate || p.installingUpdate}" in panel
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "await ctx.close();" in chat
        audio_fn = chat.split("async function mediaBlobToWav", 1)[1].split("function audioBufferToWav", 1)[0]
        assert "finally" in audio_fn and "ctx.close()" in audio_fn


class TestCssSplit:
    def test_styles_split_into_ordered_modules(self):
        from css_layout import BUNDLES, bundle_imports

        styles_dir = SRC / "styles"
        barrel = _read(SRC / "styles.css")
        assert "{" not in barrel, "styles.css should only contain ordered @import statements"
        assert bundle_imports() == [name for name, _ in BUNDLES]
        assert len(BUNDLES) <= 9
        for name, layers in BUNDLES:
            assert (styles_dir / name).is_file(), name
            assert f'@import "./styles/{name}";' in barrel
            for layer in layers:
                assert (styles_dir / "layers" / layer).is_file(), layer

    def test_final_contrast_tokens_still_present_after_split(self):
        css = "\n".join(_read(path) for path in sorted((SRC / "styles").glob("*.css")))
        assert "--text-3: #5f6775;" in css and "--text-4: #5e6674;" in css
        assert "--text-3: #b0b7c4;" in css and "--text-4: #a9b1c0;" in css


class TestTooling:
    def test_vitest_eslint_and_repo_e2e_present(self):
        pkg = json.loads(_read(CLIENT / "package.json"))
        scripts = pkg["scripts"]
        assert scripts["test"] == "vitest run"
        assert scripts["lint"] == "eslint src"
        assert scripts["e2e:smoke"] == "python3 e2e/final_packaged_smoke.py"
        dev = pkg["devDependencies"]
        for dep in ("vitest", "jsdom", "@testing-library/react", "eslint", "typescript-eslint", "eslint-plugin-react-hooks"):
            assert dep in dev, dep
        assert (CLIENT / "vitest.config.ts").is_file()
        assert (CLIENT / "eslint.config.js").is_file()
        assert (SRC / "lib" / "replay.test.ts").is_file()
        assert (SRC / "components" / "ErrorBoundary.test.tsx").is_file()
        assert (SRC / "api.test.ts").is_file()
        e2e = CLIENT / "e2e" / "w09_ui_smoke.py"
        assert e2e.is_file()
        e2e_src = _read(e2e)
        assert "/Users/chaoge" not in e2e_src
        assert "Path(__file__).resolve().parent.parent" in e2e_src
