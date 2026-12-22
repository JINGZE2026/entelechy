"""Tests for Phase3 enhancements: FileGenerator, WorkflowEngine, SchedulerV2, PushGateway."""

import asyncio
import os
import tempfile
import time

import pytest


# ═══════════════════════════════════════════════════════════════
# TestMCPManager is in test_phase2_enhancements.py
# ═══════════════════════════════════════════════════════════════


class TestFileGenerator:
    """Tests for entelechy.tools.file_generator"""

    def test_import(self):
        from entelechy.tools.file_generator import FileGenerator
        assert FileGenerator is not None

    def test_output_format_enum(self):
        from entelechy.tools.file_generator import OutputFormat
        assert OutputFormat.PPTX.value == "pptx"
        assert OutputFormat.PDF.value == "pdf"
        assert OutputFormat.PNG.value == "png"
        assert OutputFormat.MARKDOWN.value == "md"

    def test_chart_type_enum(self):
        from entelechy.tools.file_generator import ChartType
        assert ChartType.BAR.value == "bar"
        assert ChartType.LINE.value == "line"
        assert ChartType.PIE.value == "pie"

    def test_ppt_spec(self):
        from entelechy.tools.file_generator import PPTSpec, SlideContent
        spec = PPTSpec(
            title="Test Presentation",
            slides=[
                SlideContent(title="Intro", body="Hello world"),
                SlideContent(title="Data", bullets=["Point 1", "Point 2"]),
            ],
        )
        assert spec.title == "Test Presentation"
        assert len(spec.slides) == 2
        assert spec.slides[1].bullets == ["Point 1", "Point 2"]

    def test_chart_spec(self):
        from entelechy.tools.file_generator import ChartSpec, ChartType, OutputFormat
        spec = ChartSpec(
            chart_type=ChartType.BAR,
            data={"labels": ["A", "B", "C"], "values": [10, 20, 30]},
            title="Test Chart",
        )
        assert spec.chart_type == ChartType.BAR
        assert spec.format == OutputFormat.PNG

    def test_pdf_spec(self):
        from entelechy.tools.file_generator import PDFSpec
        spec = PDFSpec(title="Report", content="# Section\nHello", author="Test")
        assert spec.toc is True
        assert spec.page_size == "A4"

    def test_generator_init(self):
        from entelechy.tools.file_generator import FileGenerator
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            assert gen.output_dir == td
            assert isinstance(gen.capabilities, dict)

    def test_generate_markdown(self):
        from entelechy.tools.file_generator import FileGenerator, OutputFormat
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            result = gen.generate_markdown(
                title="Test Doc",
                content="This is a test document.",
                metadata={"author": "Entelechy", "version": 1},
            )
            assert result.format == OutputFormat.MARKDOWN
            assert os.path.exists(result.path)
            assert result.size_bytes > 0
            with open(result.path) as f:
                content = f.read()
            assert "Test Doc" in content
            assert "This is a test document." in content

    def test_generate_ppt_fallback(self):
        """PPT generation falls back to markdown if python-pptx unavailable."""
        from entelechy.tools.file_generator import FileGenerator, PPTSpec, SlideContent, OutputFormat
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            # Force no pptx capability
            gen._has_pptx = False
            spec = PPTSpec(
                title="Fallback Test",
                slides=[SlideContent(title="Slide 1", body="Content")],
            )
            result = gen.generate_ppt(spec)
            # Should get markdown fallback
            assert result.format == OutputFormat.MARKDOWN
            assert result.metadata.get("fallback") is True

    def test_generate_pdf_fallback(self):
        """PDF generation falls back to markdown if reportlab unavailable."""
        from entelechy.tools.file_generator import FileGenerator, PDFSpec, OutputFormat
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            gen._has_reportlab = False
            spec = PDFSpec(title="Fallback PDF", content="Test content")
            result = gen.generate_pdf(spec)
            assert result.format == OutputFormat.MARKDOWN
            assert result.metadata.get("fallback") is True

    def test_chart_svg_fallback(self):
        """Chart generation falls back to SVG if no charting library."""
        from entelechy.tools.file_generator import (
            FileGenerator, ChartSpec, ChartType, OutputFormat,
        )
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            gen._has_matplotlib = False
            gen._has_plotly = False
            spec = ChartSpec(
                chart_type=ChartType.BAR,
                data={"labels": ["X", "Y", "Z"], "values": [5, 10, 15]},
                title="Fallback Chart",
            )
            result = gen.generate_chart(spec)
            assert result.format == OutputFormat.SVG
            assert result.metadata.get("fallback") is True
            assert os.path.exists(result.path)

    def test_list_generated(self):
        from entelechy.tools.file_generator import FileGenerator
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            gen.generate_markdown(title="File1", content="Content1")
            gen.generate_markdown(title="File2", content="Content2")
            files = gen.list_generated()
            assert len(files) == 2

    def test_cleanup(self):
        from entelechy.tools.file_generator import FileGenerator
        with tempfile.TemporaryDirectory() as td:
            gen = FileGenerator(output_dir=td)
            gen.generate_markdown(title="Temp", content="Temp content")
            count = gen.cleanup()
            assert count >= 1
            assert gen.list_generated() == []


class TestWorkflowEngine:
    """Tests for entelechy.core.workflow_engine"""

    def test_import(self):
        from entelechy.core.workflow_engine import WorkflowEngine
        assert WorkflowEngine is not None

    def test_task_status_enum(self):
        from entelechy.core.workflow_engine import TaskStatus
        assert TaskStatus.PENDING.value == "pending"
        assert TaskStatus.SUCCESS.value == "success"
        assert TaskStatus.FAILED.value == "failed"

    def test_workflow_status_enum(self):
        from entelechy.core.workflow_engine import WorkflowStatus
        assert WorkflowStatus.RUNNING.value == "running"
        assert WorkflowStatus.COMPLETED.value == "completed"

    def test_on_failure_enum(self):
        from entelechy.core.workflow_engine import OnFailure
        assert OnFailure.FAIL_FAST.value == "fail_fast"
        assert OnFailure.SKIP_DOWNSTREAM.value == "skip_downstream"

    def test_task_node(self):
        from entelechy.core.workflow_engine import TaskNode
        node = TaskNode(task_id="t1", handler_name="my_handler", dependencies=["t0"])
        assert node.status.value == "pending"
        assert node.max_retries == 2

    def test_workflow_spec(self):
        from entelechy.core.workflow_engine import WorkflowSpec, TaskNode
        spec = WorkflowSpec(
            name="test_wf",
            tasks=[TaskNode(task_id="a"), TaskNode(task_id="b", dependencies=["a"])],
        )
        assert len(spec.tasks) == 2
        assert spec.on_failure.value == "skip_downstream"

    def test_dag_validation_no_cycle(self):
        from entelechy.core.workflow_engine import WorkflowEngine, WorkflowSpec, TaskNode
        engine = WorkflowEngine()
        spec = WorkflowSpec(
            name="valid_dag",
            tasks=[
                TaskNode(task_id="a"),
                TaskNode(task_id="b", dependencies=["a"]),
                TaskNode(task_id="c", dependencies=["a"]),
                TaskNode(task_id="d", dependencies=["b", "c"]),
            ],
        )
        wf_id = engine.create(spec)
        assert wf_id is not None

    def test_dag_validation_cycle_detected(self):
        from entelechy.core.workflow_engine import WorkflowEngine, WorkflowSpec, TaskNode
        engine = WorkflowEngine()
        spec = WorkflowSpec(
            name="cycle_dag",
            tasks=[
                TaskNode(task_id="a", dependencies=["b"]),
                TaskNode(task_id="b", dependencies=["a"]),
            ],
        )
        with pytest.raises(ValueError, match="Cycle"):
            engine.create(spec)

    def test_dag_validation_unknown_dep(self):
        from entelechy.core.workflow_engine import WorkflowEngine, WorkflowSpec, TaskNode
        engine = WorkflowEngine()
        spec = WorkflowSpec(
            name="unknown_dep",
            tasks=[TaskNode(task_id="a", dependencies=["nonexistent"])],
        )
        with pytest.raises(ValueError, match="unknown"):
            engine.create(spec)

    @pytest.mark.asyncio
    async def test_simple_workflow_execution(self):
        from entelechy.core.workflow_engine import WorkflowEngine, WorkflowSpec, TaskNode

        async def task_a(**kwargs):
            return "result_a"

        async def task_b(**kwargs):
            return "result_b"

        engine = WorkflowEngine()
        spec = WorkflowSpec(
            name="simple_wf",
            tasks=[
                TaskNode(task_id="a", handler=task_a),
                TaskNode(task_id="b", handler=task_b),
            ],
        )
        wf_id = engine.create(spec)
        result = await engine.execute(wf_id)

        assert result.status.value == "completed"
        assert result.task_results["a"].status.value == "success"
        assert result.task_results["a"].output == "result_a"
        assert result.task_results["b"].status.value == "success"

    @pytest.mark.asyncio
    async def test_sequential_workflow(self):
        from entelechy.core.workflow_engine import WorkflowEngine, WorkflowSpec, TaskNode

        order = []

        async def task_a(**kwargs):
            order.append("a")
            return "a"

        async def task_b(**kwargs):
            order.append("b")
            return "b"

        engine = WorkflowEngine()
        spec = WorkflowSpec(
            name="sequential_wf",
            tasks=[
                TaskNode(task_id="a", handler=task_a),
                TaskNode(task_id="b", handler=task_b, dependencies=["a"]),
            ],
        )
        wf_id = engine.create(spec)
        result = await engine.execute(wf_id)

        assert result.status.value == "completed"
        assert order == ["a", "b"]

    @pytest.mark.asyncio
    async def test_workflow_with_failure_skip_downstream(self):
        from entelechy.core.workflow_engine import (
            WorkflowEngine, WorkflowSpec, TaskNode, OnFailure, TaskStatus,
        )

        async def failing_task(**kwargs):
            raise RuntimeError("intentional failure")

        engine = WorkflowEngine()
        spec = WorkflowSpec(
            name="failing_wf",
            on_failure=OnFailure.SKIP_DOWNSTREAM,
            tasks=[
                TaskNode(task_id="a", handler=failing_task, max_retries=0),
                TaskNode(task_id="b", dependencies=["a"]),
            ],
        )
        wf_id = engine.create(spec)
        result = await engine.execute(wf_id)

        assert result.task_results["a"].status == TaskStatus.FAILED
        assert result.task_results["b"].status == TaskStatus.SKIPPED

    def test_list_workflows(self):
        from entelechy.core.workflow_engine import WorkflowEngine, WorkflowSpec, TaskNode
        engine = WorkflowEngine()
        spec1 = WorkflowSpec(name="wf1", tasks=[TaskNode(task_id="a")])
        spec2 = WorkflowSpec(name="wf2", tasks=[TaskNode(task_id="x")])
        engine.create(spec1)
        engine.create(spec2)
        wfs = engine.list_workflows()
        assert len(wfs) == 2


class TestSchedulerV2:
    """Tests for entelechy.evolution.scheduler_v2"""

    def test_import(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        assert SchedulerV2 is not None

    def test_trigger_type_enum(self):
        from entelechy.evolution.scheduler_v2 import TriggerType
        assert TriggerType.CRON.value == "cron"
        assert TriggerType.INTERVAL.value == "interval"
        assert TriggerType.ONCE.value == "once"
        assert TriggerType.EVENT.value == "event"

    def test_cron_expr_wildcard(self):
        from entelechy.evolution.scheduler_v2 import CronExpr
        expr = CronExpr()  # all wildcards
        assert expr.matches()

    def test_cron_expr_specific(self):
        import datetime
        from entelechy.evolution.scheduler_v2 import CronExpr
        # Match minute=0
        expr = CronExpr(minute="0")
        # Test with a time where minute is 0
        t = datetime.datetime(2026, 7, 13, 12, 0, 0).timestamp()
        assert expr.matches(t)
        # Should not match minute=30
        t2 = datetime.datetime(2026, 7, 13, 12, 30, 0).timestamp()
        assert not expr.matches(t2)

    def test_cron_expr_from_string(self):
        from entelechy.evolution.scheduler_v2 import CronExpr
        expr = CronExpr.from_string("0 9 * * 1-5")
        assert expr.minute == "0"
        assert expr.hour == "9"
        assert expr.day == "*"
        assert expr.month == "*"
        assert expr.weekday == "1-5"

    def test_cron_expr_from_string_invalid(self):
        from entelechy.evolution.scheduler_v2 import CronExpr
        with pytest.raises(ValueError):
            CronExpr.from_string("0 9 *")  # too few fields

    def test_cron_expr_range(self):
        import datetime
        from entelechy.evolution.scheduler_v2 import CronExpr
        expr = CronExpr(hour="9-17")
        t_morning = datetime.datetime(2026, 7, 13, 10, 0, 0).timestamp()
        t_night = datetime.datetime(2026, 7, 13, 22, 0, 0).timestamp()
        assert expr.matches(t_morning)
        assert not expr.matches(t_night)

    def test_add_cron_job(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        scheduler = SchedulerV2()
        job_id = scheduler.add_cron("daily_report", "0 9 * * *")
        assert job_id.startswith("job_")
        assert scheduler.get_job(job_id) is not None

    def test_add_interval_job(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        scheduler = SchedulerV2()
        job_id = scheduler.add_interval("health_check", interval_s=60)
        assert job_id.startswith("job_")

    def test_add_once_job(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        scheduler = SchedulerV2()
        job_id = scheduler.add_once("cleanup", run_at=time.time() + 3600)
        assert job_id.startswith("job_")

    def test_add_event_job(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        scheduler = SchedulerV2()
        job_id = scheduler.add_event("on_deploy", event_name="deploy_complete")
        assert job_id.startswith("job_")

    def test_remove_job(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        scheduler = SchedulerV2()
        job_id = scheduler.add_cron("test", "0 * * * *")
        assert scheduler.remove(job_id) is True
        assert scheduler.get_job(job_id) is None

    def test_pause_resume_job(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2, ScheduleStatus
        scheduler = SchedulerV2()
        job_id = scheduler.add_cron("test", "0 * * * *")
        scheduler.pause_job(job_id)
        assert scheduler.get_job(job_id).status == ScheduleStatus.PAUSED
        scheduler.resume_job(job_id)
        assert scheduler.get_job(job_id).status == ScheduleStatus.ACTIVE

    def test_scheduler_status(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        scheduler = SchedulerV2()
        scheduler.add_cron("job1", "0 9 * * *")
        scheduler.add_interval("job2", interval_s=300)
        status = scheduler.get_status()
        assert status["total_jobs"] == 2
        assert status["active"] == 2

    def test_persistence(self):
        from entelechy.evolution.scheduler_v2 import SchedulerV2
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            persist_path = f.name
        try:
            scheduler = SchedulerV2(persist_path=persist_path)
            scheduler.add_cron("persisted_job", "0 9 * * *")
            scheduler._save(persist_path)

            # Load in new instance
            scheduler2 = SchedulerV2(persist_path=persist_path)
            assert len(scheduler2.jobs) == 1
            assert "persisted_job" in [j.name for j in scheduler2.jobs.values()]
        finally:
            os.unlink(persist_path)


class TestPushGateway:
    """Tests for entelechy.gateway.push_gateway"""

    def test_import(self):
        from entelechy.gateway.push_gateway import PushGateway
        assert PushGateway is not None

    def test_channel_enum(self):
        from entelechy.gateway.push_gateway import Channel
        assert Channel.WEBHOOK.value == "webhook"
        assert Channel.SLACK.value == "slack"
        assert Channel.DISCORD.value == "discord"
        assert Channel.TELEGRAM.value == "telegram"
        assert Channel.DINGTALK.value == "dingtalk"
        assert Channel.FEISHU.value == "feishu"
        assert Channel.CONSOLE.value == "console"

    def test_message_priority_enum(self):
        from entelechy.gateway.push_gateway import MessagePriority
        assert MessagePriority.LOW.value == "low"
        assert MessagePriority.URGENT.value == "urgent"

    def test_channel_config(self):
        from entelechy.gateway.push_gateway import ChannelConfig, Channel
        config = ChannelConfig(
            channel=Channel.SLACK,
            endpoint="https://hooks.slack.com/xxx",
            token="xoxb-xxx",
            rate_limit_per_min=30,
        )
        assert config.channel == Channel.SLACK
        assert config.rate_limit_per_min == 30

    def test_push_message(self):
        from entelechy.gateway.push_gateway import PushMessage, Channel, MessagePriority
        msg = PushMessage(
            title="Test", body="Hello", channel=Channel.CONSOLE,
            priority=MessagePriority.HIGH,
        )
        assert msg.msg_id.startswith("msg_")
        assert msg.priority == MessagePriority.HIGH

    def test_gateway_init(self):
        from entelechy.gateway.push_gateway import PushGateway
        gateway = PushGateway()
        # Console channel should be auto-registered
        channels = gateway.get_channels()
        assert len(channels) >= 1

    def test_register_channel(self):
        from entelechy.gateway.push_gateway import PushGateway, ChannelConfig, Channel
        gateway = PushGateway()
        gateway.register_channel(ChannelConfig(
            channel=Channel.WEBHOOK,
            endpoint="https://example.com/hook",
        ))
        channels = gateway.get_channels()
        assert Channel.WEBHOOK in channels

    def test_remove_channel(self):
        from entelechy.gateway.push_gateway import PushGateway, ChannelConfig, Channel
        gateway = PushGateway()
        gateway.register_channel(ChannelConfig(channel=Channel.WEBHOOK, endpoint="https://example.com"))
        assert gateway.remove_channel(Channel.WEBHOOK) is True
        assert Channel.WEBHOOK not in gateway.get_channels()

    @pytest.mark.asyncio
    async def test_send_console(self):
        from entelechy.gateway.push_gateway import (
            PushGateway, PushMessage, Channel, DeliveryStatus,
        )
        gateway = PushGateway()
        msg = PushMessage(title="Test", body="Console output", channel=Channel.CONSOLE)
        receipt = await gateway.send(msg)
        assert receipt.status == DeliveryStatus.SENT

    @pytest.mark.asyncio
    async def test_send_disabled_channel(self):
        from entelechy.gateway.push_gateway import (
            PushGateway, PushMessage, Channel, ChannelConfig, DeliveryStatus,
        )
        gateway = PushGateway()
        gateway.register_channel(ChannelConfig(
            channel=Channel.WEBHOOK, endpoint="https://example.com", enabled=False,
        ))
        msg = PushMessage(title="Test", body="Should fail", channel=Channel.WEBHOOK)
        receipt = await gateway.send(msg)
        assert receipt.status == DeliveryStatus.FAILED

    @pytest.mark.asyncio
    async def test_broadcast(self):
        from entelechy.gateway.push_gateway import PushGateway, Channel, DeliveryStatus
        gateway = PushGateway()
        results = await gateway.broadcast(
            title="Broadcast", body="To console only",
            channels=[Channel.CONSOLE],
        )
        assert len(results) >= 1
        assert all(r.status == DeliveryStatus.SENT for r in results)

    def test_subscription(self):
        from entelechy.gateway.push_gateway import PushGateway, Channel
        gateway = PushGateway()
        sub_id = gateway.subscribe("alerts", channels=[Channel.CONSOLE])
        assert sub_id.startswith("sub_")
        assert gateway.unsubscribe(sub_id) is True

    def test_gateway_status(self):
        from entelechy.gateway.push_gateway import PushGateway
        gateway = PushGateway()
        status = gateway.get_status()
        assert "channels" in status
        assert "subscriptions" in status

    def test_formatters(self):
        from entelechy.gateway.push_gateway import PushGateway, PushMessage, Channel
        gateway = PushGateway()
        msg = PushMessage(title="Hello", body="World", channel=Channel.SLACK)
        result = gateway._fmt_slack(msg)
        assert isinstance(result, dict)
        assert "text" in result

        result = gateway._fmt_discord(msg)
        assert isinstance(result, dict)
        assert "content" in result

        result = gateway._fmt_dingtalk(msg)
        assert isinstance(result, dict)
        assert result["msgtype"] == "markdown"

        result = gateway._fmt_feishu(msg)
        assert isinstance(result, dict)
        assert result["msg_type"] == "text"
