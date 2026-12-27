"""Gradio Web UI for Entelechy — browser-based demo interface.

FIXED: Gradio 6.x compatibility (was written for 4.x).
Key changes:
  - Chatbot: avatar_images (tuple of str/None)
  - Chatbot history: [[user, bot]] → dict {"role":..., "content":...} style
  - Chatbot: bubble_full_width → removed (use css)
  - DataFrame: minor param updates
  - Blocks theme: .set() attr names may differ

REDESIGNED: Modern dark-themed UI with polished visuals.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Generator

import gradio as gr

from entelechy.config import AgentConfig
from entelechy import __version__
from entelechy.core.native_agent import NativeAgent
from entelechy.memory.session_manager import SessionManager
from entelechy.memory.skill_memory import SkillMemory

logger = logging.getLogger(__name__)

# Gradio version detection for compatibility
_GRADIO_MAJOR = int(gr.__version__.split(".")[0])


class EntelechyWebUI:
    """Gradio-based web interface for Entelechy."""

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self.session_mgr = SessionManager(config.memory.db_path)
        self._agent: NativeAgent | None = None
        # Persistent event-loop thread to avoid "Event loop is closed" errors
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._loop_lock = threading.Lock()
        self._start_loop_thread()

    def _start_loop_thread(self) -> None:
        """Start a background thread that owns a single event loop forever."""
        def _run_loop():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_forever()

        self._loop_thread = threading.Thread(target=_run_loop, daemon=True)
        self._loop_thread.start()
        # Wait until the loop is ready
        while self._loop is None:
            time.sleep(0.01)

    def _ensure_loop(self):
        """Ensure the event loop is running, restart if closed."""
        with self._loop_lock:
            if self._loop is None or self._loop.is_closed():
                self._loop = None
                self._loop_thread = None
                self._start_loop_thread()

    def _run(self, coro):
        """Run an async coroutine in the persistent event loop (thread-safe).

        Auto-restarts the loop if it was closed (e.g. by Gradio 6.x internals).
        Retries once after restart to handle transient shutdown races.
        """
        for attempt in range(2):
            self._ensure_loop()
            if self._loop is None or self._loop.is_closed():
                if attempt == 0:
                    logger.warning("Event loop closed on attempt %d, restarting", attempt + 1)
                    continue
                raise RuntimeError("Event loop is not available after restart")
            try:
                future = asyncio.run_coroutine_threadsafe(coro, self._loop)
                return future.result(timeout=30)  # 30-second timeout for responsive UI
            except RuntimeError as exc:
                if "Event loop is closed" in str(exc) and attempt == 0:
                    logger.warning("Event loop closed during execution, restarting: %s", exc)
                    # Force loop restart on next iteration
                    with self._loop_lock:
                        if self._loop and not self._loop.is_closed():
                            self._loop.call_soon_threadsafe(self._loop.stop)
                    continue
                raise

    def _get_agent(self) -> NativeAgent:
        """Lazy-initialize and return the NativeAgent."""
        if self._agent is None:
            self._agent = NativeAgent(self.config)
        return self._agent

    # ------------------------------------------------------------------
    # Task mode handlers
    # ------------------------------------------------------------------

    def task_respond(self, message: str, task_mode: bool, session_id: str) -> tuple[str, str, str]:
        """Process a task mode message and return plan + results + session_id."""
        if not message.strip():
            return "", "", session_id

        if not session_id:
            session_id = self.session_mgr.create_session(title=message[:30])

        self.session_mgr.add_message(session_id, "user", message)
        agent = self._get_agent()

        try:
            from entelechy.core.task_engine import TaskEngine, TaskStatus

            engine = TaskEngine(agent)
            # Auto-confirm in web UI for now (could add confirmation UI later)
            task = self._run(engine.create_task(message, auto_confirm=True))

            # Build plan display
            plan_md = "### 📋 执行计划\n\n"
            for i, step in enumerate(task.plan, 1):
                plan_md += f"{i}. {step.description}\n"

            # Execute task
            completed_task = self._run(engine.execute_task(task.id))

            # Build results display
            results_md = "### ✅ 执行结果\n\n"
            for step in completed_task.plan:
                if step.status.value == "completed" and step.result:
                    result_text = step.result.get("answer", "") if isinstance(step.result, dict) else str(step.result)
                    results_md += f"**✅ {step.description}**\n\n{result_text[:800]}\n\n---\n\n"
                elif step.status.value == "failed":
                    results_md += f"**❌ {step.description}**\n\n错误: {step.error}\n\n---\n\n"
                elif step.status.value == "skipped":
                    results_md += f"**⏭️ {step.description}** (已跳过)\n\n---\n\n"

            # Save assistant response
            full_response = f"{plan_md}\n{results_md}"
            self.session_mgr.add_message(session_id, "assistant", full_response)

            return plan_md, results_md, session_id

        except TimeoutError:
            error_msg = "⏱ 请求超时，请检查网络连接或API配置后重试。"
            return error_msg, error_msg, session_id
        except Exception as exc:
            error_msg = f"❌ Error: {exc}"
            logger.exception("Task mode failed")
            return error_msg, error_msg, session_id

    # ------------------------------------------------------------------
    # Chat handlers
    # ------------------------------------------------------------------

    def chat_respond(self, message: str, history: list, session_id: str):
        """Process a chat message with streaming output.

        Yields (history, session_id) progressively for real-time UI updates.
        Gradio 6.x supports generator-based streaming for Chatbot components.
        """
        if not message.strip():
            yield history, session_id
            return

        if not session_id:
            session_id = self.session_mgr.create_session(title=message[:30])

        self.session_mgr.add_message(session_id, "user", message)
        agent = self._get_agent()

        # Add user message to history first
        if _GRADIO_MAJOR >= 5:
            history.append({"role": "user", "content": message})
            history.append({"role": "assistant", "content": ""})
        else:
            history.append([message, ""])

        try:
            # --- Streaming path: chat_stream (simple conversation) ---
            if not (hasattr(agent, '_needs_tools') and agent._needs_tools(message)):
                buffer = ""
                try:
                    for chunk in self._run_iter(agent.chat_stream(message)):
                        buffer += chunk
                        if _GRADIO_MAJOR >= 5:
                            history[-1] = {"role": "assistant", "content": buffer}
                        else:
                            history[-1] = [message, buffer]
                        yield history, session_id
                except Exception:
                    # If streaming fails, fall through to non-stream ReAct
                    if not buffer:
                        raise
                answer = buffer
            # --- Streaming path: run_stream (tool-using tasks) ---
            elif hasattr(agent, 'run_stream') and agent.use_native_tools:
                parts = []
                try:
                    for chunk in self._run_iter(agent.run_stream(message)):
                        try:
                            import json as _json
                            event = _json.loads(chunk)
                            etype = event.get("type", "")
                            if etype == "thought":
                                parts.append(f"💭 **思考**: {event['content']}\n\n")
                            elif etype == "action":
                                tool_name = event.get("tool", "?")
                                parts.append(f"🔧 **调用工具**: `{tool_name}`\n\n")
                            elif etype == "observation":
                                obs = event.get("content", "")
                                if len(obs) > 500:
                                    obs = obs[:500] + "..."
                                parts.append(f"📊 **结果**: {obs}\n\n")
                            elif etype == "answer":
                                parts.append(event.get("content", ""))
                        except (ValueError, KeyError):
                            parts.append(chunk)
                        current = "".join(parts)
                        if _GRADIO_MAJOR >= 5:
                            history[-1] = {"role": "assistant", "content": current}
                        else:
                            history[-1] = [message, current]
                        yield history, session_id
                except Exception:
                    if not parts:
                        raise
                answer = "".join(parts)
            # --- Non-streaming fallback: ReAct ---
            else:
                if agent.use_native_tools:
                    result = self._run(agent.run_with_tools(message))
                else:
                    result = self._run(agent.run(message))
                answer = result.answer
                if result.tool_calls:
                    answer += f"\n\n`🛠 Tools: {len(result.tool_calls)} | Iterations: {result.iterations}`"
                if _GRADIO_MAJOR >= 5:
                    history[-1] = {"role": "assistant", "content": answer}
                else:
                    history[-1] = [message, answer]
                yield history, session_id

        except TimeoutError:
            answer = "⏱ 请求超时，请检查网络连接或API配置后重试。"
            logger.warning("Chat request timed out")
        except ConnectionError as exc:
            answer = f"🔌 连接失败，请检查API配置: {exc}"
            logger.warning("Chat connection error: %s", exc)
        except RuntimeError as exc:
            if "Event loop" in str(exc):
                answer = "🔄 内部事件循环异常，请刷新页面重试。"
            else:
                answer = f"❌ 运行时错误: {exc}"
            logger.exception("Chat runtime error")
        except Exception as exc:
            answer = f"❌ Error: {exc}"
            logger.exception("Chat failed")

        # Final update with complete answer (handles error cases too)
        self.session_mgr.add_message(session_id, "assistant", answer)
        if _GRADIO_MAJOR >= 5:
            history[-1] = {"role": "assistant", "content": answer}
        else:
            history[-1] = [message, answer]
        yield history, session_id

    def _run_iter(self, async_gen):
        """Synchronously iterate an async generator using the shared event loop."""
        self._ensure_loop()
        if self._loop is None or self._loop.is_closed():
            raise RuntimeError("Event loop not available for streaming")
        try:
            while True:
                future = asyncio.run_coroutine_threadsafe(
                    async_gen.__anext__(), self._loop
                )
                chunk = future.result(timeout=30)
                yield chunk
        except StopAsyncIteration:
            pass
        except StopIteration:
            pass

    def load_session_history(self, session_id: str) -> list:
        """Load messages from a session into Gradio chat format."""
        if not session_id:
            return []
        msgs = self.session_mgr.get_messages(session_id)
        history = []
        if _GRADIO_MAJOR >= 5:
            for m in msgs:
                history.append({"role": m.role, "content": m.content})
        else:
            user_msg = None
            for m in msgs:
                if m.role == "user":
                    user_msg = m.content
                elif m.role == "assistant" and user_msg is not None:
                    history.append([user_msg, m.content])
                    user_msg = None
        return history

    def get_session_choices(self) -> list:
        """Return list of (label, value) for session dropdown."""
        sessions = self.session_mgr.list_sessions(limit=50)
        return [
            (f"{s.title} ({s.message_count} msgs)", s.id)
            for s in sessions
        ]

    # ------------------------------------------------------------------
    # Skills handlers
    # ------------------------------------------------------------------

    def get_skills_data(self) -> list:
        """Return skills as list of rows for gr.DataFrame."""
        skill_memory = SkillMemory(skill_dir=self.config.evolution.skill_dir)
        all_skills = skill_memory.list_skills()
        return [
            [
                skill.name,
                str(skill.metadata.get("version", "-")),
                str(skill.metadata.get("use_count", "-")),
                f"{skill.metadata.get('success_rate', 0):.2f}",
                skill.metadata.get("created_at", "-")[:10],
                skill.metadata.get("description", "")[:60],
            ]
            for skill in all_skills
        ]

    # ------------------------------------------------------------------
    # Config handler
    # ------------------------------------------------------------------

    def get_config_json(self) -> str:
        """Return current config as formatted JSON."""
        cfg = self.config
        data = {
            "llm": {
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
                "base_url": cfg.llm.base_url,
                "temperature": cfg.llm.temperature,
                "max_tokens": cfg.llm.max_tokens,
            },
            "memory": {
                "db_path": cfg.memory.db_path,
                "working_window": cfg.memory.working_window,
                "recall_top_k": cfg.memory.recall_top_k,
            },
            "evolution": {
                "skill_dir": cfg.evolution.skill_dir,
                "complexity_threshold": cfg.evolution.complexity_threshold,
            },
            "tools": {
                "default_timeout": cfg.tools.default_timeout,
                "code_execute_timeout": cfg.tools.code_execute_timeout,
            },
        }
        return json.dumps(data, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------------
    # Build UI
    # ------------------------------------------------------------------

    def build(self) -> gr.Blocks:
        """Build and return the Gradio Blocks interface."""

        self._custom_css = """
        /* ========== Global Resets & Typography ========== */
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

        .gradio-container {
            font-family: 'Inter', system-ui, -apple-system, sans-serif !important;
        }

        /* ========== Header ========== */
        .entelechy-header {
            text-align: center;
            padding: 28px 0 12px 0;
        }
        .entelechy-header h1 {
            font-size: 2.4rem;
            font-weight: 700;
            letter-spacing: -0.5px;
            margin: 0 0 6px 0;
            background: linear-gradient(135deg, #60a5fa 0%, #a78bfa 50%, #f472b6 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            background-clip: text;
        }
        .entelechy-subtitle {
            color: #94a3b8;
            font-size: 0.9rem;
            letter-spacing: 1.5px;
            font-weight: 300;
            margin: 0;
        }

        /* ========== Status Bar ========== */
        .status-bar {
            display: flex;
            gap: 10px;
            justify-content: center;
            flex-wrap: wrap;
            padding: 10px 0 4px 0;
        }
        .status-pill {
            background: rgba(100, 116, 139, 0.1);
            border: 1px solid rgba(100, 116, 139, 0.2);
            border-radius: 20px;
            padding: 4px 14px;
            font-size: 0.72rem;
            color: #94a3b8;
            letter-spacing: 0.3px;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }
        .status-pill .dot {
            display: inline-block;
            width: 6px;
            height: 6px;
            border-radius: 50%;
            background: #34d399;
            box-shadow: 0 0 6px rgba(52, 211, 153, 0.5);
            animation: pulse-dot 2s ease-in-out infinite;
        }
        @keyframes pulse-dot {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.5; }
        }

        /* ========== Cards ========== */
        .feature-card {
            background: rgba(30, 41, 59, 0.5);
            border: 1px solid rgba(71, 85, 105, 0.3);
            border-radius: 16px;
            padding: 24px;
            margin-bottom: 16px;
            transition: border-color 0.2s ease;
        }
        .feature-card:hover {
            border-color: rgba(139, 92, 246, 0.4);
        }
        .feature-card h4 {
            margin: 0 0 8px 0;
            font-size: 1rem;
            font-weight: 600;
            color: #e2e8f0;
        }
        .feature-card p {
            margin: 0;
            color: #94a3b8;
            font-size: 0.85rem;
            line-height: 1.6;
        }

        /* ========== Chat Area ========== */
        .chat-input-area {
            border-top: 1px solid rgba(71, 85, 105, 0.3);
            padding-top: 12px;
        }

        /* ========== Sidebar ========== */
        .sidebar-section {
            padding: 0 4px;
        }
        .sidebar-section h3 {
            font-size: 0.8rem;
            font-weight: 600;
            color: #64748b;
            text-transform: uppercase;
            letter-spacing: 1px;
            margin: 16px 0 8px 0;
        }
        .sidebar-divider {
            border: none;
            border-top: 1px solid rgba(71, 85, 105, 0.2);
            margin: 12px 0;
        }
        .shortcut-item {
            font-size: 0.8rem;
            color: #94a3b8;
            padding: 3px 0;
        }
        .shortcut-item code {
            background: rgba(139, 92, 246, 0.15);
            color: #c4b5fd;
            padding: 1px 6px;
            border-radius: 4px;
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.75rem;
        }

        /* ========== About Page ========== */
        .about-container {
            max-width: 680px;
            margin: 0 auto;
            padding: 24px 0;
        }
        .about-title {
            text-align: center;
            font-size: 1.6rem;
            font-weight: 700;
            color: #e2e8f0;
            margin-bottom: 4px;
        }
        .about-subtitle {
            text-align: center;
            color: #64748b;
            font-size: 0.9rem;
            margin-bottom: 28px;
            letter-spacing: 1px;
        }
        .about-footer {
            text-align: center;
            color: #475569;
            font-size: 0.75rem;
            margin-top: 36px;
            padding-top: 16px;
            border-top: 1px solid rgba(71, 85, 105, 0.2);
        }

        /* ========== Tab Styling ========== */
        .tab-nav button {
            font-size: 0.85rem !important;
            letter-spacing: 0.3px;
        }

        /* ========== Dataframe ========== */
        .gr-dataframe {
            border-radius: 12px !important;
            overflow: hidden;
        }
        """

        # --- Theme: Modern dark with glassmorphism accents ---
        try:
            self._theme = gr.themes.Default(
                primary_hue="violet",
                secondary_hue="blue",
                neutral_hue="slate",
                font=["Inter", "system-ui", "sans-serif"],
                font_mono=["JetBrains Mono", "monospace"],
            ).set(
                body_background_fill="#0f172a",
                body_background_fill_dark="#0f172a",
                body_text_color="#e2e8f0",
                body_text_color_dark="#e2e8f0",
                body_text_color_subdued="#94a3b8",
                background_fill_primary="#1e293b",
                background_fill_primary_dark="#1e293b",
                background_fill_secondary="#0f172a",
                background_fill_secondary_dark="#0f172a",
                border_color_primary="#334155",
                border_color_primary_dark="#334155",
                border_color_accent="#7c3aed",
                border_color_accent_dark="#7c3aed",
                color_accent="#8b5cf6",
                color_accent_soft="#8b5cf630",
                block_background_fill="#1e293b",
                block_background_fill_dark="#1e293b",
                block_border_color="#334155",
                block_border_color_dark="#334155",
                block_border_width="1px",
                block_radius="14px",
                block_shadow="0 4px 24px rgba(0,0,0,0.15)",
                block_title_text_color="#cbd5e1",
                block_title_text_color_dark="#cbd5e1",
                block_label_text_color="#94a3b8",
                block_label_text_color_dark="#94a3b8",
                input_background_fill="#0f172a",
                input_background_fill_dark="#0f172a",
                input_border_color="#334155",
                input_border_color_dark="#334155",
                input_border_color_focus="#8b5cf6",
                input_border_color_focus_dark="#8b5cf6",
                input_placeholder_color="#64748b",
                input_text_color="#e2e8f0",
                input_text_color_dark="#e2e8f0",
                button_primary_background_fill="linear-gradient(135deg, #7c3aed, #3b82f6)",
                button_primary_background_fill_hover="linear-gradient(135deg, #6d28d9, #2563eb)",
                button_primary_background_fill_dark="linear-gradient(135deg, #7c3aed, #3b82f6)",
                button_primary_text_color="#ffffff",
                button_primary_text_color_dark="#ffffff",
                button_primary_border_color="transparent",
                button_primary_border_color_dark="transparent",
                button_primary_shadow="0 2px 12px rgba(124, 58, 237, 0.3)",
                button_secondary_background_fill="#1e293b",
                button_secondary_background_fill_hover="#334155",
                button_secondary_background_fill_dark="#1e293b",
                button_secondary_text_color="#94a3b8",
                button_secondary_text_color_dark="#94a3b8",
                button_secondary_border_color="#334155",
                button_secondary_border_color_dark="#334155",
                button_cancel_background_fill="#991b1b",
                button_cancel_background_fill_hover="#7f1d1d",
                button_cancel_text_color="#fecaca",
                checkbox_background_color="#1e293b",
                checkbox_background_color_selected="#7c3aed",
                checkbox_border_color="#475569",
                checkbox_border_color_focus="#8b5cf6",
                checkbox_label_text_color="#cbd5e1",
                radius_xl="16px",
                radius_lg="14px",
                radius_md="10px",
                radius_sm="8px",
                shadow_drop="0 4px 24px rgba(0,0,0,0.2)",
                shadow_drop_lg="0 8px 40px rgba(0,0,0,0.3)",
                chatbot_code_background_color="#0f172a",
                chatbot_code_text_color="#e2e8f0",
                accordion_text_color="#cbd5e1",
                accordion_text_color_dark="#cbd5e1",
                table_text_color="#cbd5e1",
                table_text_color_dark="#cbd5e1",
                table_even_background_fill="#1e293b",
                table_even_background_fill_dark="#1e293b",
                table_odd_background_fill="#162032",
                table_odd_background_fill_dark="#162032",
                table_border_color="#334155",
                table_border_color_dark="#334155",
            )
        except Exception:
            self._theme = gr.themes.Soft()

        with gr.Blocks(
            title="Entelechy — 自进化 AI",
        ) as demo:

            # ===== Header (WHITE theme for visibility) =====
            gr.HTML(
                """
                <div style="text-align:center; padding:28px 0 12px 0; background: linear-gradient(135deg, #ffffff 0%, #f8fafc 100%); border-radius: 16px; margin-bottom: 12px;">
                    <h1 style="font-size:2.4rem; font-weight:700; letter-spacing:-0.5px; margin:0 0 6px 0; color: #1e293b;">Entelechy</h1>
                    <p style="color: #64748b; font-size:0.9rem; letter-spacing:1.5px; font-weight:300; margin:0;">POTENTIAL → ACTUALITY · 潜能成实，智随境生</p>
                </div>
                <div style="display:flex; gap:10px; justify-content:center; flex-wrap:wrap; padding:10px 0 4px 0;">
                    <span style="background: rgba(100,116,139,0.1); border:1px solid rgba(100,116,139,0.2); border-radius:20px; padding:4px 14px; font-size:0.72rem; color:#64748b; letter-spacing:0.3px; display:inline-flex; align-items:center; gap:6px;"><span style="display:inline-block; width:6px; height:6px; border-radius:50%; background:#34d399; box-shadow:0 0 6px rgba(52,211,153,0.5);"></span>五层认知记忆</span>
                    <span style="background: rgba(100,116,139,0.1); border:1px solid rgba(100,116,139,0.2); border-radius:20px; padding:4px 14px; font-size:0.72rem; color:#64748b; letter-spacing:0.3px; display:inline-flex; align-items:center; gap:6px;"><span style="display:inline-block; width:6px; height:6px; border-radius:50%; background:#34d399; box-shadow:0 0 6px rgba(52,211,153,0.5);"></span>三引擎进化</span>
                    <span style="background: rgba(100,116,139,0.1); border:1px solid rgba(100,116,139,0.2); border-radius:20px; padding:4px 14px; font-size:0.72rem; color:#64748b; letter-spacing:0.3px; display:inline-flex; align-items:center; gap:6px;"><span style="display:inline-block; width:6px; height:6px; border-radius:50%; background:#34d399; box-shadow:0 0 6px rgba(52,211,153,0.5);"></span>Harness 安全约束</span>
                    <span style="background: rgba(100,116,139,0.1); border:1px solid rgba(100,116,139,0.2); border-radius:20px; padding:4px 14px; font-size:0.72rem; color:#64748b; letter-spacing:0.3px; display:inline-flex; align-items:center; gap:6px;"><span style="display:inline-block; width:6px; height:6px; border-radius:50%; background:#34d399; box-shadow:0 0 6px rgba(52,211,153,0.5);"></span>多模型支持</span>
                </div>
                """
            )

            # Session state
            session_state = gr.State("")

            with gr.Tabs():

                # ===== 🎯 Task Mode Tab =====
                with gr.TabItem("🎯 任务模式", id="task"):
                    with gr.Row(equal_height=False):
                        with gr.Column(scale=4):
                            gr.HTML(
                                """
                                <div style="margin-bottom:12px;">
                                    <h3 style="color:#e2e8f0; font-size:1.1rem; margin:0;">结构化任务执行</h3>
                                    <p style="color:#94a3b8; font-size:0.8rem; margin:4px 0 0 0;">
                                        自动规划 → 分步执行 → 结果汇总
                                    </p>
                                </div>
                                """
                            )
                            task_input = gr.Textbox(
                                label="",
                                placeholder="描述你的任务，例如：分析项目代码结构并生成报告",
                                lines=3,
                                show_label=False,
                            )
                            with gr.Row():
                                task_submit_btn = gr.Button("🚀 执行任务", variant="primary")
                                task_clear_btn = gr.Button("🗑 清空", variant="secondary")

                            plan_output = gr.Markdown(label="执行计划")
                            results_output = gr.Markdown(label="执行结果")

                        with gr.Column(scale=1, min_width=240):
                            gr.HTML(
                                """
                                <div class="sidebar-section">
                                    <h3>任务模式说明</h3>
                                    <div class="shortcut-item" style="color:#fbbf24;">● 自动分解任务步骤</div>
                                    <div class="shortcut-item" style="color:#34d399;">● 逐歩执行并跟踪</div>
                                    <div class="shortcut-item" style="color:#60a5fa;">● 汇总最终结果</div>
                                </div>
                                <hr class="sidebar-divider">
                                <div class="sidebar-section">
                                    <h3>内置技能</h3>
                                    <div class="shortcut-item">🔍 网络研究</div>
                                    <div class="shortcut-item">💻 代码分析</div>
                                    <div class="shortcut-item">📊 数据处理</div>
                                    <div class="shortcut-item">📄 文档处理</div>
                                    <div class="shortcut-item">📋 任务规划</div>
                                </div>
                                """
                            )

                    task_session_state = gr.State("")

                    def _clear_task():
                        return "", "", ""

                    task_submit_btn.click(
                        self.task_respond,
                        inputs=[task_input, gr.State(True), task_session_state],
                        outputs=[plan_output, results_output, task_session_state],
                    )
                    task_clear_btn.click(_clear_task, outputs=[task_input, plan_output, results_output])

                # ===== 💬 Chat Tab =====

                # ===== 💬 Chat Tab =====
                with gr.TabItem("💬 对话", id="chat"):
                    with gr.Row(equal_height=False):
                        # Left: Chat area
                        with gr.Column(scale=4):
                            # Gradio 4.x compatibility — safe kwargs only
                            chatbot_kwargs: dict = {
                                "label": "",
                                "height": 560,
                            }
                            if _GRADIO_MAJOR >= 6:
                                # Gradio 6.x: avatar_images is the only extra param
                                chatbot_kwargs["avatar_images"] = (
                                    "https://api.dicebear.com/9.x/initials/svg?seed=U&backgroundColor=334155&textColor=94a3b8&fontSize=42",
                                    "https://api.dicebear.com/9.x/initials/svg?seed=E&backgroundColor=7c3aed&textColor=ffffff&fontSize=42",
                                )
                            elif _GRADIO_MAJOR == 5:
                                chatbot_kwargs["type"] = "messages"
                                chatbot_kwargs["avatar_images"] = (
                                    "https://api.dicebear.com/9.x/initials/svg?seed=U&backgroundColor=334155&textColor=94a3b8&fontSize=42",
                                    "https://api.dicebear.com/9.x/initials/svg?seed=E&backgroundColor=7c3aed&textColor=ffffff&fontSize=42",
                                )
                            elif _GRADIO_MAJOR == 4:
                                # Gradio 4.x: use avatar_images (not avatar_image)
                                chatbot_kwargs["bubble_full_width"] = False
                                chatbot_kwargs["show_copy_button"] = True
                                chatbot_kwargs["avatar_images"] = (
                                    "https://api.dicebear.com/9.x/initials/svg?seed=U&backgroundColor=334155&textColor=94a3b8&fontSize=42",
                                    "https://api.dicebear.com/9.x/initials/svg?seed=E&backgroundColor=7c3aed&textColor=ffffff&fontSize=42",
                                )
                            else:
                                # Gradio 3.x and below
                                chatbot_kwargs["bubble_full_width"] = False
                                chatbot_kwargs["show_copy_button"] = True

                            chatbot = gr.Chatbot(**chatbot_kwargs)

                            with gr.Row():
                                msg_input = gr.Textbox(
                                    label="",
                                    placeholder="输入消息与 Entelechy 对话 · 按 Enter 发送",
                                    lines=1,
                                    scale=8,
                                    show_label=False,
                                )
                                submit_btn = gr.Button("发送", variant="primary", scale=1, min_width=80)
                            with gr.Row():
                                clear_btn = gr.Button("🗑  清空", variant="secondary", size="sm")
                                new_chat_btn = gr.Button("✦ 新会话", variant="secondary", size="sm")

                        # Right: Sidebar
                        with gr.Column(scale=1, min_width=240):
                            gr.HTML('<div class="sidebar-section"><h3>会话</h3></div>')
                            session_dropdown = gr.Dropdown(
                                label="",
                                choices=self.get_session_choices(),
                                value="",
                                show_label=False,
                                allow_custom_value=True,
                            )
                            with gr.Row():
                                refresh_sessions_btn = gr.Button("↻ 刷新", size="sm", min_width=60)

                            gr.HTML('<hr class="sidebar-divider">')
                            gr.HTML(
                                """
                                <div class="sidebar-section">
                                    <h3>模式</h3>
                                    <div class="shortcut-item" style="color:#34d399;">● 自由对话 → 流式响应</div>
                                    <div class="shortcut-item" style="color:#fbbf24;">● 任务执行 → ReAct 工具</div>
                                </div>
                                """
                            )
                            gr.HTML('<hr class="sidebar-divider">')
                            gr.HTML(
                                """
                                <div class="sidebar-section">
                                    <h3>快捷命令</h3>
                                    <div class="shortcut-item"><code>/task</code> 强制工具模式</div>
                                    <div class="shortcut-item"><code>/attach</code> 上传文件</div>
                                    </div>
                                """
                            )
                            gr.HTML(
                                f"""
                                <div style="text-align:center; color:#475569; font-size:0.7rem; margin-top:32px; letter-spacing:0.5px;">
                                    Entelechy v{__version__}<br>
                                    丝路新途团队
                                </div>
                                """
                            )

                    # Event handlers
                    submit_btn.click(
                        self.chat_respond,
                        inputs=[msg_input, chatbot, session_state],
                        outputs=[chatbot, session_state],
                    ).then(lambda: "", outputs=msg_input)

                    msg_input.submit(
                        self.chat_respond,
                        inputs=[msg_input, chatbot, session_state],
                        outputs=[chatbot, session_state],
                    ).then(lambda: "", outputs=msg_input)

                    def _clear_chat():
                        """Clear chat UI and reset agent conversation state."""
                        if self._agent is not None:
                            self._agent._conversation_history.clear()
                            self._agent._last_history_mode = None
                        return [], ""

                    clear_btn.click(_clear_chat, outputs=[chatbot, session_state])
                    new_chat_btn.click(_clear_chat, outputs=[chatbot, session_state])

                    refresh_sessions_btn.click(
                        self.get_session_choices,
                        outputs=session_dropdown,
                    )

                    def _on_session_select(session_id: str):
                        history = self.load_session_history(session_id)
                        return history, session_id

                    session_dropdown.change(
                        _on_session_select,
                        inputs=session_dropdown,
                        outputs=[chatbot, session_state],
                    )

                # ===== 🛠 Skills Tab =====
                with gr.TabItem("⚡ 技能", id="skills"):
                    gr.HTML(
                        """
                        <div style="margin-bottom:16px;">
                            <h2 style="color:#e2e8f0; font-size:1.3rem; margin:0 0 4px 0;">已沉淀技能</h2>
                            <p style="color:#64748b; font-size:0.85rem; margin:0;">从成功交互中自动结晶的通用能力</p>
                        </div>
                        """
                    )
                    skills_df = gr.Dataframe(
                        headers=["名称", "版本", "使用次数", "成功率", "创建日期", "描述"],
                        value=self.get_skills_data(),
                        interactive=False,
                        wrap=True,
                        column_widths=["20%", "10%", "12%", "12%", "15%", "31%"],
                    )
                    refresh_skills_btn = gr.Button("↻ 刷新", variant="secondary")
                    refresh_skills_btn.click(self.get_skills_data, outputs=skills_df)

                # ===== 📜 History Tab =====
                with gr.TabItem("📋 历史", id="history"):
                    gr.HTML(
                        """
                        <div style="margin-bottom:16px;">
                            <h2 style="color:#e2e8f0; font-size:1.3rem; margin:0 0 4px 0;">会话历史</h2>
                            <p style="color:#64748b; font-size:0.85rem; margin:0;">浏览和管理历史交互记录</p>
                        </div>
                        """
                    )
                    history_df = gr.Dataframe(
                        headers=["ID", "标题", "消息数", "创建时间", "更新时间"],
                        value=[],
                        interactive=False,
                        column_widths=["15%", "35%", "12%", "19%", "19%"],
                    )
                    refresh_history_btn = gr.Button("↻ 刷新", variant="secondary")

                    def _get_history_rows():
                        sessions = self.session_mgr.list_sessions(limit=50)
                        return [
                            [s.id, s.title[:40], str(s.message_count), s.created_at[:16], s.updated_at[:16]]
                            for s in sessions
                        ]

                    refresh_history_btn.click(_get_history_rows, outputs=history_df)
                    demo.load(_get_history_rows, outputs=history_df)

                # ===== ⚙️ Config Tab =====
                with gr.TabItem("⚙ 配置", id="config"):
                    gr.HTML(
                        """
                        <div style="margin-bottom:16px;">
                            <h2 style="color:#e2e8f0; font-size:1.3rem; margin:0 0 4px 0;">当前配置</h2>
                            <p style="color:#64748b; font-size:0.85rem; margin:0;">运行时参数与模型设置</p>
                        </div>
                        """
                    )
                    config_json = gr.Code(
                        value=self.get_config_json(),
                        language="json",
                        interactive=False,
                    )
                    refresh_config_btn = gr.Button("↻ 刷新", variant="secondary")
                    refresh_config_btn.click(self.get_config_json, outputs=config_json)

                # ===== 📖 About Tab =====
                with gr.TabItem("◈ 关于", id="about"):
                    gr.HTML(
                        """
                        <div class="about-container">
                            <div class="about-title">Entelechy</div>
                            <div class="about-subtitle">/ɛnˈtɛləki/ — The Self-Realizing Agent</div>

                            <div class="feature-card">
                                <h4>🧠 五层认知记忆</h4>
                                <p>L1 工作记忆 → L2 情景记忆 → L3 语义记忆 → L4 程序记忆 → L5 元认知记忆</p>
                            </div>

                            <div class="feature-card">
                                <h4>🔄 三引擎进化</h4>
                                <p>Skill Extractor → Skill Optimizer → Anti-Pattern Library</p>
                            </div>

                            <div class="feature-card">
                                <h4>🛡 Harness Engineering</h4>
                                <p>先免疫，后执行 · Immunity Before Execution</p>
                            </div>

                            <div class="about-footer">
                                丝路新途团队 · 中国国际大学生创新大赛（2026）
                            </div>
                        </div>
                        """
                    )

        return demo


def launch_web_ui(config_path: str | None = None, share: bool = False, port: int = 7860) -> None:
    """Launch the Gradio web UI."""
    # Configure logging BEFORE any Gradio imports to suppress noisy output
    logging.basicConfig(level=logging.INFO)
    for noisy in ("httpx", "urllib3", "httpcore", "openai", "anthropic", "gradio", "uvicorn"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if config_path:
        config = AgentConfig.from_file(config_path)
    else:
        config = AgentConfig.load_default()

    ui = EntelechyWebUI(config)
    demo = ui.build()
    # Gradio 6.0+: theme/css moved from Blocks() to launch()
    launch_kwargs = dict(share=share, server_port=port, show_error=True, quiet=True)
    if _GRADIO_MAJOR >= 6:
        launch_kwargs["theme"] = ui._theme
        launch_kwargs["css"] = ui._custom_css
    demo.launch(**launch_kwargs)
