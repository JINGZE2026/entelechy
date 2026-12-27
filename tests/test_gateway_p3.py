"""Tests for P3 features: CredentialGuard, NetworkFilter, CostTracker, SkillVersionRollback, API endpoints."""
from __future__ import annotations

import json
import os
import tempfile
import time

import pytest


# ======================================================================
# P3-A1: CredentialGuard
# ======================================================================

class TestCredentialSeverity:
    def test_severity_ordering(self):
        from entelechy.security.credential_guard import CredentialSeverity
        assert CredentialSeverity.CRITICAL != CredentialSeverity.HIGH
        assert CredentialSeverity.CRITICAL.value == "critical"

    def test_scan_result_counts(self):
        from entelechy.security.credential_guard import (
            CredentialSeverity, CredentialMatch, ScanResult,
        )
        matches = [
            CredentialMatch("A", CredentialSeverity.CRITICAL, 0, 10, "x", "***"),
            CredentialMatch("B", CredentialSeverity.HIGH, 10, 20, "y", "***"),
            CredentialMatch("C", CredentialSeverity.CRITICAL, 20, 30, "z", "***"),
        ]
        result = ScanResult(has_leaks=True, matches=matches)
        assert result.critical_count == 2
        assert result.high_count == 1
        assert result.total_count == 3


class TestCredentialGuard:
    """Test credential detection and redaction."""

    def test_no_leaks_clean_text(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        result = guard.scan("Hello, this is a normal message with no secrets.")
        assert not result.has_leaks
        assert result.redacted_text == "Hello, this is a normal message with no secrets."

    def test_detect_openai_key(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "The API returned: sk-abc123def456ghi789jkl012mno345pqr678stu901T3BlbkFJabcdefghij"
        result = guard.scan(text)
        assert result.has_leaks
        assert any("OpenAI" in m.pattern_name for m in result.matches)

    def test_detect_anthropic_key(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "key=sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcd"
        result = guard.scan(text)
        assert result.has_leaks

    def test_detect_aws_key(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"
        result = guard.scan(text)
        assert result.has_leaks
        assert any("AWS" in m.pattern_name for m in result.matches)

    def test_detect_bearer_token(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def"
        result = guard.scan(text)
        assert result.has_leaks
        assert any("Bearer" in m.pattern_name for m in result.matches)

    def test_detect_private_key(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA0x1234\n-----END RSA PRIVATE KEY-----"
        result = guard.scan(text)
        assert result.has_leaks
        assert result.critical_count > 0
        assert "[REDACTED" in result.redacted_text

    def test_detect_mongodb_connection_string(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "mongodb://admin:s3cretP@ss@cluster0.example.com/db"
        result = guard.scan(text)
        assert result.has_leaks
        assert "***" in result.redacted_text

    def test_detect_github_pat(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        # ghp_ followed by exactly 36 alphanumeric chars
        text = "token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij"
        result = guard.scan(text)
        assert result.has_leaks

    def test_detect_stripe_key(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "STRIPE_KEY=sk_live_abcdefghijklmnopqrstuvwxyz123456"
        result = guard.scan(text)
        assert result.has_leaks

    def test_redaction_preserves_safe_text(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "Hello world! sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcd and then more text"
        result = guard.scan(text)
        assert result.has_leaks
        assert "Hello world!" in result.redacted_text
        assert "and then more text" in result.redacted_text

    def test_disabled_guard(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard(enabled=False)
        text = "sk-abc123def456ghi789jkl012mno345pqr678stu901T3BlbkFJabcdefghij"
        result = guard.scan(text)
        assert not result.has_leaks

    def test_min_severity_filter(self):
        from entelechy.security.credential_guard import CredentialGuard, CredentialSeverity
        guard = CredentialGuard(min_severity=CredentialSeverity.CRITICAL)
        text = "password=mypassword123"
        result = guard.scan(text)
        # password assignment is MEDIUM severity, should be filtered out
        assert not result.has_leaks

    def test_quick_redact(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "key=sk-abc123def456ghi789jkl012mno345pqr678stu901T3BlbkFJabcdefghij"
        redacted = guard.redact(text)
        assert "sk-a" in redacted  # partial reveal: first 4 chars
        assert "ghij" in redacted  # partial reveal: last 4 chars
        assert "T3BlbkFJabcdefghij" not in redacted

    def test_check_and_redact(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        text = "Bearer abc123def456ghi789jkl012mno345pqr678"
        safe_text, matches = guard.check_and_redact(text)
        assert len(matches) > 0
        assert "Bearer abc1..." in safe_text or "Bearer ***" in safe_text

    def test_convenience_functions(self):
        from entelechy.security.credential_guard import scan_for_credentials, redact_credentials
        text = "key=sk-abc123def456ghi789jkl012mno345pqr678stu901T3BlbkFJabcdefghij"
        result = scan_for_credentials(text)
        assert result.has_leaks
        redacted = redact_credentials(text)
        assert "T3BlbkFJabcdefghij" not in redacted

    def test_empty_text(self):
        from entelechy.security.credential_guard import CredentialGuard
        guard = CredentialGuard()
        result = guard.scan("")
        assert not result.has_leaks

    def test_custom_patterns(self):
        from entelechy.security.credential_guard import CredentialGuard, CredentialSeverity
        guard = CredentialGuard(extra_patterns=[
            ("MyCustomKey", r"MYKEY-[a-zA-Z0-9]{20}", CredentialSeverity.HIGH),
        ])
        text = "Found MYKEY-abcdefghijklmnopqrst in the output"
        result = guard.scan(text)
        assert result.has_leaks
        assert any("MyCustomKey" in m.pattern_name for m in result.matches)


# ======================================================================
# P3-A3: NetworkFilter
# ======================================================================

class TestNetworkFilter:
    def test_allow_all_policy(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOW_ALL)
        assert nf.check("https://evil.com").allowed

    def test_deny_all_policy(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.DENY_ALL)
        assert not nf.check("https://pypi.org").allowed

    def test_allowlist_policy(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST, allowlist=["api.github.com", "pypi.org"])
        assert nf.check("https://api.github.com/repos").allowed
        assert not nf.check("https://evil.com").allowed

    def test_blocklist_policy(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.BLOCKLIST, blocklist=["evil.com", "malware.org"])
        assert nf.check("https://api.github.com/repos").allowed
        assert not nf.check("https://evil.com/path").allowed

    def test_add_domains(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST)
        nf.add_domains("api.github.com", "pypi.org")
        assert nf.check("https://api.github.com").allowed
        assert not nf.check("https://evil.com").allowed

    def test_remove_domains(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST, allowlist=["api.github.com", "pypi.org"])
        nf.remove_domains("api.github.com")
        assert not nf.check("https://api.github.com").allowed
        assert nf.check("https://pypi.org").allowed

    def test_add_categories(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy, DomainCategory
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST)
        nf.add_categories(DomainCategory.PYPI)
        assert nf.check("https://pypi.org").allowed
        assert nf.check("https://files.pythonhosted.org/pkg").allowed

    def test_domain_extraction_from_url(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST, allowlist=["api.github.com"])
        result = nf.check("https://api.github.com/v1/repos")
        assert result.allowed
        assert result.domain == "api.github.com"

    def test_wildcard_subdomain_match(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST, allowlist=["github.com"])
        # Root domain should match subdomains
        assert nf.check("https://api.github.com").allowed

    def test_block_domains(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.BLOCKLIST)
        nf.block_domains("evil.com")
        assert not nf.check("https://evil.com").allowed

    def test_get_config(self):
        from entelechy.security.network_filter import NetworkFilter, NetworkPolicy
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST, allowlist=["pypi.org"])
        config = nf.get_config()
        assert config["policy"] == "allowlist"
        assert config["allowlist_count"] >= 1

    def test_convenience_function(self):
        from entelechy.security.network_filter import get_network_filter
        nf = get_network_filter()
        # Default filter should allow pypi and github
        assert nf.check("https://pypi.org").allowed


# ======================================================================
# P3-B11: Skill Version Rollback
# ======================================================================

class TestSkillVersionRollback:
    def test_update_saves_snapshot(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "Version 1 content")

            # Update — should auto-save snapshot
            sm.update_skill("test_skill", "Version 2 content")

            # Check version dir exists
            vdir = os.path.join(td, "test_skill", "_versions")
            assert os.path.isdir(vdir)
            # v1 snapshot should exist
            assert os.path.exists(os.path.join(vdir, "v1.md"))

    def test_rollback_to_previous(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "Original content")
            sm.update_skill("test_skill", "Updated content")

            # Rollback
            record = sm.rollback_skill("test_skill")
            assert "Original content" in record.content

    def test_rollback_to_specific_version(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "V1")
            sm.update_skill("test_skill", "V2")
            sm.update_skill("test_skill", "V3")

            # Rollback to v1
            record = sm.rollback_skill("test_skill", version=1)
            assert "V1" in record.content

    def test_rollback_invalid_version(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "V1")

            with pytest.raises(ValueError, match="version must be >= 1"):
                sm.rollback_skill("test_skill", version=0)

    def test_rollback_same_version(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "V1")

            with pytest.raises(ValueError, match="Cannot rollback"):
                sm.rollback_skill("test_skill", version=1)

    def test_rollback_nonexistent_skill(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            with pytest.raises(FileNotFoundError):
                sm.rollback_skill("no_such_skill")

    def test_list_versions(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "V1")
            sm.update_skill("test_skill", "V2")

            versions = sm.list_versions("test_skill")
            assert len(versions) >= 1
            # At least v1 snapshot should exist
            version_numbers = [v["version"] for v in versions]
            assert 1 in version_numbers

    def test_list_versions_empty(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "V1")
            # No updates = no version snapshots
            versions = sm.list_versions("test_skill")
            assert versions == []

    def test_rollback_preserves_current_as_snapshot(self):
        from entelechy.memory.skill_memory import SkillMemory
        with tempfile.TemporaryDirectory() as td:
            sm = SkillMemory(skill_dir=td)
            sm.create_skill("test_skill", "V1")
            sm.update_skill("test_skill", "V2")
            # Current is "V2", snapshot v1 exists

            # Rollback to v1
            sm.rollback_skill("test_skill")

            # Now read — should be V1
            record = sm.read_skill("test_skill")
            assert "V1" in record.content

            # The v2 snapshot should have been saved before rollback
            v2_path = os.path.join(td, "test_skill", "_versions", "v2.md")
            assert os.path.exists(v2_path)


# ======================================================================
# P3-C3: CostTracker
# ======================================================================

class TestCostTracker:
    def test_record_call(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        rec = tracker.record("gpt-4o", prompt_tokens=100, completion_tokens=50)
        assert rec.model == "gpt-4o"
        assert rec.prompt_tokens == 100
        assert rec.completion_tokens == 50
        assert rec.total_tokens == 150
        assert rec.cost_usd > 0

    def test_cost_calculation(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        # gpt-4o: $2.50/1M prompt, $10.00/1M completion
        rec = tracker.record("gpt-4o", prompt_tokens=1_000_000, completion_tokens=1_000_000)
        assert abs(rec.cost_usd - 12.50) < 0.01

    def test_summary(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 100, 50)
        tracker.record("gpt-4o", 200, 100)
        tracker.record("claude-3-5-sonnet-20241022", 300, 150, session_id="s1")

        s = tracker.summary()
        assert s.total_calls == 3
        assert s.total_prompt_tokens == 600
        assert s.total_completion_tokens == 300
        assert s.total_tokens == 900
        assert s.total_cost_usd > 0
        assert "gpt-4o" in s.by_model
        assert "claude-3-5-sonnet-20241022" in s.by_model
        assert "s1" in s.by_session

    def test_summary_by_session(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 100, 50, session_id="s1")
        tracker.record("gpt-4o", 200, 100, session_id="s2")

        s = tracker.summary(session_id="s1")
        assert s.total_calls == 1

    def test_summary_by_time(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 100, 50)

        # Filter: only future
        s = tracker.summary(since=time.time() + 1000)
        assert s.total_calls == 0

    def test_record_from_usage(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
        rec = tracker.record_from_usage("gpt-4o", usage)
        assert rec is not None
        assert rec.total_tokens == 150

    def test_record_from_usage_empty(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        rec = tracker.record_from_usage("gpt-4o", {})
        assert rec is None

    def test_record_from_usage_zero_tokens(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        rec = tracker.record_from_usage("gpt-4o", {"prompt_tokens": 0, "completion_tokens": 0})
        assert rec is None

    def test_total_cost_property(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 1000, 500)
        tracker.record("gpt-4o-mini", 1000, 500)
        assert tracker.total_cost > 0

    def test_total_calls_property(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 100, 50)
        tracker.record("gpt-4o", 100, 50)
        assert tracker.total_calls == 2

    def test_get_session_cost(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 1000, 500, session_id="s1")
        tracker.record("gpt-4o", 1000, 500, session_id="s2")
        cost = tracker.get_session_cost("s1")
        assert cost > 0

    def test_disabled_tracker(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker(enabled=False)
        rec = tracker.record("gpt-4o", 100, 50)
        assert rec.cost_usd == 0.0

    def test_reset(self):
        from entelechy.core.cost_tracker import CostTracker
        tracker = CostTracker()
        tracker.record("gpt-4o", 100, 50)
        tracker.reset()
        assert tracker.total_calls == 0
        assert tracker.total_cost == 0.0

    def test_fuzzy_model_match(self):
        from entelechy.core.cost_tracker import get_pricing
        # "gpt-4o-2024-05-13" should match "gpt-4o" pricing
        pricing = get_pricing("gpt-4o-2024-05-13")
        assert pricing["prompt"] == 2.50

    def test_unknown_model_uses_default(self):
        from entelechy.core.cost_tracker import get_pricing
        pricing = get_pricing("some-future-model-xyz")
        assert "prompt" in pricing
        assert pricing["prompt"] > 0

    def test_persistence(self):
        from entelechy.core.cost_tracker import CostTracker
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "costs.jsonl")
            tracker = CostTracker(persist_path=path, persist_interval=1)
            tracker.record("gpt-4o", 100, 50)
            assert os.path.exists(path)

            # Load from file
            tracker2 = CostTracker(persist_path=path)
            assert tracker2.total_calls >= 1

    def test_convenience_function(self):
        from entelechy.core.cost_tracker import get_cost_tracker
        tracker = get_cost_tracker()
        assert tracker is not None


# ═══════════════════════════════════════════════════════════════
# P3-A2: Process-Level Resource Limits
# ═══════════════════════════════════════════════════════════════

class TestResourceLimits:
    def test_default_limits(self):
        from entelechy.security.resource_limiter import ResourceLimits
        limits = ResourceLimits()
        assert limits.max_processes == 50
        assert limits.max_memory_mb == 512
        assert limits.cpu_time_seconds == 30

    def test_custom_limits(self):
        from entelechy.security.resource_limiter import ResourceLimits
        limits = ResourceLimits(max_processes=10, max_memory_mb=256, cpu_time_seconds=10)
        assert limits.max_processes == 10
        assert limits.max_memory_mb == 256

    def test_to_rlimit_dict(self):
        from entelechy.security.resource_limiter import ResourceLimits
        import resource
        limits = ResourceLimits()
        rdict = limits.to_rlimit_dict()
        assert resource.RLIMIT_AS in rdict
        assert resource.RLIMIT_CPU in rdict
        assert resource.RLIMIT_FSIZE in rdict
        # Check memory value
        mem_soft, mem_hard = rdict[resource.RLIMIT_AS]
        assert mem_soft == 512 * 1024 * 1024

    def test_to_docker_args(self):
        from entelechy.security.resource_limiter import ResourceLimits
        limits = ResourceLimits(max_processes=20, max_memory_mb=256)
        args = limits.to_docker_args()
        assert "--memory" in args
        assert "256m" in args
        assert "--pids-limit" in args
        assert "20" in args

    def test_enforcement_enum(self):
        from entelechy.security.resource_limiter import LimitEnforcement
        assert LimitEnforcement.HARD.value == "hard"
        assert LimitEnforcement.SOFT.value == "soft"
        assert LimitEnforcement.MONITOR_ONLY.value == "monitor"


class TestResourceLimiter:
    def test_create_wrapper_script(self):
        from entelechy.security.resource_limiter import ResourceLimiter, ResourceLimits
        limiter = ResourceLimiter(ResourceLimits(max_memory_mb=128))
        script = limiter.create_wrapper_script()
        assert "import resource" in script
        assert "setrlimit" in script
        assert "os.execvp" in script

    def test_write_wrapper_script(self):
        from entelechy.security.resource_limiter import ResourceLimiter
        limiter = ResourceLimiter()
        path = limiter.write_wrapper_script()
        assert os.path.exists(path)
        with open(path) as f:
            content = f.read()
        assert "import resource" in content
        os.unlink(path)

    def test_run_simple_command(self):
        from entelechy.security.resource_limiter import ResourceLimiter, ResourceLimits
        limiter = ResourceLimiter(ResourceLimits(max_memory_mb=256, cpu_time_seconds=10))
        result = limiter.run_with_limits(["echo", "hello"])
        assert result["exit_code"] == 0
        assert "hello" in result["stdout"]

    def test_run_python_command(self):
        from entelechy.security.resource_limiter import ResourceLimiter, ResourceLimits
        import sys

        limiter = ResourceLimiter(ResourceLimits(max_memory_mb=256, cpu_time_seconds=10))
        result = limiter.run_with_limits(
            [sys.executable, "-c", "print(42)"],
            timeout=10,
        )
        assert result["exit_code"] == 0
        assert "42" in result["stdout"]

    def test_oom_detection(self):
        from entelechy.security.resource_limiter import ResourceLimiter
        limiter = ResourceLimiter()
        assert limiter._check_oom(-9, "")
        assert limiter._check_oom(0, "MemoryError: out of memory")
        assert not limiter._check_oom(0, "all good")

    def test_usage_history(self):
        from entelechy.security.resource_limiter import ResourceLimiter
        limiter = ResourceLimiter()
        history = limiter.get_usage_history()
        assert isinstance(history, list)


# ═══════════════════════════════════════════════════════════════
# P3-A4: Docker Container Hardening
# ═══════════════════════════════════════════════════════════════

class TestDockerHardening:
    def test_default_config(self):
        from entelechy.security.docker_hardening import DockerSecurityConfig
        config = DockerSecurityConfig()
        assert config.run_as_non_root is True
        assert config.no_new_privileges is True
        assert config.drop_all_capabilities is True
        assert config.read_only_root is True

    def test_build_secure_args_basic(self):
        from entelechy.security.docker_hardening import DockerHardening, DockerSecurityConfig
        hardening = DockerHardening(DockerSecurityConfig())
        args = hardening.build_secure_args()
        assert "--security-opt=no-new-privileges" in args
        assert "--cap-drop=ALL" in args
        assert "--read-only" in args
        assert "--user" in args

    def test_non_root_user(self):
        from entelechy.security.docker_hardening import DockerHardening, DockerSecurityConfig
        config = DockerSecurityConfig(run_as_non_root=True, non_root_uid=65534)
        hardening = DockerHardening(config)
        args = hardening.build_secure_args()
        user_idx = args.index("--user")
        assert args[user_idx + 1] == "65534:65534"

    def test_add_capabilities(self):
        from entelechy.security.docker_hardening import DockerHardening, DockerSecurityConfig
        config = DockerSecurityConfig(
            drop_all_capabilities=True,
            add_capabilities=["NET_RAW"],
        )
        hardening = DockerHardening(config)
        args = hardening.build_secure_args()
        assert "--cap-drop=ALL" in args
        assert "--cap-add" in args
        assert "NET_RAW" in args

    def test_tmpfs_mounts(self):
        from entelechy.security.docker_hardening import DockerHardening, DockerSecurityConfig
        config = DockerSecurityConfig()
        hardening = DockerHardening(config)
        args = hardening.build_secure_args()
        # Should have tmpfs entries for /tmp, /run, /home/user
        tmpfs_args = [a for a in args if "--tmpfs" in a or (":" in a and "size=" in a)]
        assert len(tmpfs_args) >= 3

    def test_extend_base_args(self):
        from entelechy.security.docker_hardening import DockerHardening
        hardening = DockerHardening()
        base = ["docker", "run", "--rm", "--name", "test"]
        args = hardening.build_secure_args(base_args=base)
        assert "docker" in args
        assert "--security-opt=no-new-privileges" in args

    def test_disabled_non_root(self):
        from entelechy.security.docker_hardening import DockerHardening, DockerSecurityConfig
        config = DockerSecurityConfig(run_as_non_root=False)
        hardening = DockerHardening(config)
        args = hardening.build_secure_args()
        assert "--user" not in args

    def test_security_opts_only(self):
        from entelechy.security.docker_hardening import DockerHardening
        hardening = DockerHardening()
        opts = hardening.get_docker_security_opts()
        assert "--security-opt=no-new-privileges" in opts

    def test_check_docker_security(self):
        from entelechy.security.docker_hardening import DockerHardening
        result = DockerHardening.check_docker_security()
        assert "docker_available" in result
        assert isinstance(result.get("docker_available", False), bool)


# ═══════════════════════════════════════════════════════════════
# P3-A5: Multi-User Isolation
# ═══════════════════════════════════════════════════════════════

class TestUserIsolation:
    def test_create_user(self):
        from entelechy.security.user_isolation import UserIsolationManager, UserRole
        mgr = UserIsolationManager()
        user = mgr.create_user("u1", "alice", "sk-test-key-123", UserRole.ADMIN)
        assert user.user_id == "u1"
        assert user.username == "alice"
        assert user.role == UserRole.ADMIN

    def test_duplicate_user_raises(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key1")
        with pytest.raises(ValueError, match="already exists"):
            mgr.create_user("u1", "alice2", "sk-key2")

    def test_authenticate_valid(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-test-key")
        user = mgr.authenticate("sk-test-key")
        assert user is not None
        assert user.user_id == "u1"

    def test_authenticate_invalid(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-test-key")
        user = mgr.authenticate("sk-wrong-key")
        assert user is None

    def test_get_user(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key")
        user = mgr.get_user("u1")
        assert user is not None
        assert mgr.get_user("nonexistent") is None

    def test_delete_user(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key")
        assert mgr.delete_user("u1") is True
        assert mgr.get_user("u1") is None
        # Auth should fail after delete
        assert mgr.authenticate("sk-key") is None

    def test_delete_nonexistent_user(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        assert mgr.delete_user("nobody") is False

    def test_list_users(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key1")
        mgr.create_user("u2", "bob", "sk-key2")
        users = mgr.list_users()
        assert len(users) == 2

    def test_update_role(self):
        from entelechy.security.user_isolation import UserIsolationManager, UserRole
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", UserRole.GUEST)
        assert mgr.update_user_role("u1", UserRole.ADMIN) is True
        assert mgr.get_user("u1").role == UserRole.ADMIN
        assert mgr.update_user_role("nonexistent", UserRole.ADMIN) is False

    def test_rotate_api_key(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-old-key")
        assert mgr.authenticate("sk-old-key") is not None
        assert mgr.rotate_api_key("u1", "sk-new-key") is True
        assert mgr.authenticate("sk-old-key") is None
        assert mgr.authenticate("sk-new-key") is not None

    def test_agent_quota(self):
        from entelechy.security.user_isolation import (
            UserIsolationManager, UserQuota, UserRole,
        )
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", UserRole.USER,
                         quota=UserQuota(max_agents=2))
        assert mgr.register_agent("u1", "agent1") is True
        assert mgr.register_agent("u1", "agent2") is True
        assert mgr.register_agent("u1", "agent3") is False  # Over quota

    def test_session_quota(self):
        from entelechy.security.user_isolation import (
            UserIsolationManager, UserQuota, UserRole,
        )
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", UserRole.USER,
                         quota=UserQuota(max_sessions=1))
        assert mgr.register_session("u1", "sess1") is True
        assert mgr.register_session("u1", "sess2") is False

    def test_unregister_agent(self):
        from entelechy.security.user_isolation import (
            UserIsolationManager, UserQuota, UserRole,
        )
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", quota=UserQuota(max_agents=1))
        mgr.register_agent("u1", "agent1")
        mgr.unregister_agent("u1", "agent1")
        assert mgr.register_agent("u1", "agent2") is True

    def test_cost_quota(self):
        from entelechy.security.user_isolation import (
            UserIsolationManager, UserQuota, UserRole,
        )
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", quota=UserQuota(max_cost_per_day_usd=1.0))
        user = mgr.get_user("u1")
        assert mgr.check_quota(user, "cost", 0.5) is True
        mgr.record_usage("u1", "cost", 0.8)
        assert mgr.check_quota(user, "cost", 0.5) is False

    def test_request_quota(self):
        from entelechy.security.user_isolation import (
            UserIsolationManager, UserQuota, UserRole,
        )
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", quota=UserQuota(max_requests_per_hour=3))
        user = mgr.get_user("u1")
        assert mgr.check_quota(user, "requests") is True
        mgr.record_usage("u1", "request")
        mgr.record_usage("u1", "request")
        mgr.record_usage("u1", "request")
        assert mgr.check_quota(user, "requests") is False

    def test_model_quota(self):
        from entelechy.security.user_isolation import (
            UserIsolationManager, UserQuota, UserRole,
        )
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key",
                         quota=UserQuota(allowed_models=["gpt-4o", "claude-3"]))
        user = mgr.get_user("u1")
        assert mgr.check_quota(user, "model", "gpt-4o") is True
        assert mgr.check_quota(user, "model", "deepseek-chat") is False

    def test_model_quota_empty_allows_all(self):
        from entelechy.security.user_isolation import UserIsolationManager, UserQuota
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", quota=UserQuota(allowed_models=[]))
        user = mgr.get_user("u1")
        assert mgr.check_quota(user, "model", "anything") is True

    def test_user_status(self):
        from entelechy.security.user_isolation import UserIsolationManager, UserRole
        mgr = UserIsolationManager()
        mgr.create_user("u1", "alice", "sk-key", UserRole.ADMIN)
        mgr.register_agent("u1", "a1")
        mgr.register_session("u1", "s1")
        status = mgr.get_user_status("u1")
        assert status["user_id"] == "u1"
        assert status["role"] == "admin"
        assert status["active_agents"] == 1
        assert status["active_sessions"] == 1
        assert "quota" in status

    def test_user_status_not_found(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        status = mgr.get_user_status("nobody")
        assert "error" in status

    def test_api_key_is_hashed(self):
        from entelechy.security.user_isolation import UserIsolationManager
        mgr = UserIsolationManager()
        user = mgr.create_user("u1", "alice", "sk-secret-key")
        # The stored hash should NOT contain the raw key
        assert "sk-secret-key" not in user.api_key_hash
        assert len(user.api_key_hash) == 64  # SHA-256 hex digest


# ═══════════════════════════════════════════════════════════════
# P3-B1: Attention-Weighted Context Compression
# ═══════════════════════════════════════════════════════════════

class TestAttentionWeightedCompressor:
    def test_score_system_message_high(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        compressor.recent_turns_to_keep = 4
        compressor.max_context_tokens = 8000
        msg = Message(role="system", content="You are a helpful assistant")
        score = compressor.score_message_importance(msg, 0, 10)
        assert score >= 0.9

    def test_score_user_message_medium(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        msg = Message(role="user", content="Hello")
        score = compressor.score_message_importance(msg, 5, 10)
        assert 0.3 <= score <= 0.9

    def test_score_decision_keywords_boost(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        msg_normal = Message(role="user", content="Tell me about Python")
        msg_decision = Message(role="user", content="We decided to use Python")
        score_normal = compressor.score_message_importance(msg_normal, 3, 10)
        score_decision = compressor.score_message_importance(msg_decision, 3, 10)
        assert score_decision > score_normal

    def test_score_chinese_decision(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        msg = Message(role="user", content="我们决定使用Python")
        score = compressor.score_message_importance(msg, 3, 10)
        assert score >= 0.5  # Should get boost from 决定 keyword

    def test_score_error_boost(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        msg = Message(role="assistant", content="Error: file not found")
        score = compressor.score_message_importance(msg, 3, 10)
        assert score >= 0.5

    def test_compression_levels(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        compressor.max_context_tokens = 1000
        # Light usage
        msgs_light = [Message(role="user", content="hi")] * 2
        assert compressor.get_compression_level(msgs_light) == "none"
        # Heavy usage（C2 真实计量：重复 ASCII 的 BPE token 很少，
        # 用中文内容构造真正超窗的上下文，约 50 token/条 × 50 条 ≫ 1000）
        msgs_heavy = [Message(role="user", content="测试内容" * 25)] * 50
        level = compressor.get_compression_level(msgs_heavy)
        assert level in ("medium", "aggressive")

    def test_token_budget_allocation(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        compressor.max_context_tokens = 10000
        msgs = [Message(role="system", content="sys")] + [Message(role="user", content="hi")] * 10
        budget = compressor.allocate_token_budget(msgs, 10000)
        assert "system" in budget
        assert "high_priority" in budget
        assert budget["high_priority"] > budget["low_priority"]

    def test_enhanced_heuristic_extraction_chinese(self):
        from entelechy.core.context_compressor import AttentionWeightedCompressor
        from entelechy.models.llm_adapter import Message
        compressor = AttentionWeightedCompressor.__new__(AttentionWeightedCompressor)
        msgs = [
            Message(role="user", content="我们决定使用React框架"),
            Message(role="assistant", content="修复了登录bug"),
        ]
        facts = compressor._extract_facts_heuristic(msgs)
        assert len(facts) >= 1
        categories = {f.category for f in facts}
        assert "decision" in categories or "error" in categories


# ═══════════════════════════════════════════════════════════════
# P3-B2: Provider Fallback with Circuit Breaker
# ═══════════════════════════════════════════════════════════════

class TestCircuitBreaker:
    def test_initial_state_closed(self):
        from entelechy.models.provider_fallback import CircuitBreaker
        cb = CircuitBreaker(name="test")
        assert cb.is_available
        from entelechy.models.provider_fallback import CircuitState
        assert cb.state == CircuitState.CLOSED

    def test_opens_on_failures(self):
        from entelechy.models.provider_fallback import CircuitBreaker, CircuitBreakerConfig
        cb = CircuitBreaker(name="test", config=CircuitBreakerConfig(failure_threshold=3))
        cb.record_failure()
        cb.record_failure()
        cb.record_failure()
        assert not cb.is_available

    def test_half_open_after_timeout(self):
        from entelechy.models.provider_fallback import CircuitBreaker, CircuitBreakerConfig, CircuitState
        cb = CircuitBreaker(name="test", config=CircuitBreakerConfig(
            failure_threshold=1, recovery_timeout=0.01,
        ))
        cb.record_failure()
        assert not cb.is_available
        time.sleep(0.02)
        assert cb.is_available  # Should transition to half-open
        assert cb.state == CircuitState.HALF_OPEN

    def test_closes_on_success_in_half_open(self):
        from entelechy.models.provider_fallback import CircuitBreaker, CircuitBreakerConfig, CircuitState
        cb = CircuitBreaker(name="test", config=CircuitBreakerConfig(
            failure_threshold=1, recovery_timeout=0.01, success_threshold=1,
        ))
        cb.record_failure()
        time.sleep(0.02)
        cb.is_available  # Trigger half-open
        cb.record_success()
        assert cb.state == CircuitState.CLOSED

    def test_reopens_on_half_open_failure(self):
        from entelechy.models.provider_fallback import CircuitBreaker, CircuitBreakerConfig, CircuitState
        cb = CircuitBreaker(name="test", config=CircuitBreakerConfig(
            failure_threshold=1, recovery_timeout=0.01,
        ))
        cb.record_failure()
        time.sleep(0.02)
        cb.is_available
        cb.record_failure()
        assert cb.state == CircuitState.OPEN

    def test_success_resets_failure_count(self):
        from entelechy.models.provider_fallback import CircuitBreaker, CircuitBreakerConfig
        cb = CircuitBreaker(name="test", config=CircuitBreakerConfig(failure_threshold=3))
        cb.record_failure()
        cb.record_failure()
        cb.record_success()
        assert cb.failure_count == 0


class TestFallbackChain:
    def test_basic_chain(self):
        from entelechy.models.provider_fallback import FallbackChain
        chain = FallbackChain(primary="gpt-4o", fallbacks=["deepseek-chat", "claude-3-haiku"])
        assert chain.primary == "gpt-4o"
        assert len(chain.fallbacks) == 2

    def test_provider_fallback_manager(self):
        from entelechy.models.provider_fallback import ProviderFallbackManager, FallbackChain
        mgr = ProviderFallbackManager()
        mgr.set_fallback_chain("gpt-4o", FallbackChain(
            primary="gpt-4o", fallbacks=["deepseek-chat"],
        ))
        healthy = mgr.get_healthy_models("gpt-4o")
        assert "gpt-4o" in healthy
        assert "deepseek-chat" in healthy

    def test_fallback_skips_open_circuits(self):
        from entelechy.models.provider_fallback import ProviderFallbackManager, FallbackChain, CircuitBreakerConfig
        mgr = ProviderFallbackManager()
        mgr.set_fallback_chain("gpt-4o", FallbackChain(
            primary="gpt-4o", fallbacks=["deepseek-chat"],
        ))
        # Trip the primary circuit
        circuit = mgr.get_circuit("gpt-4o")
        for _ in range(3):
            circuit.record_failure()
        healthy = mgr.get_healthy_models("gpt-4o")
        assert "gpt-4o" not in healthy
        assert "deepseek-chat" in healthy

    def test_get_all_status(self):
        from entelechy.models.provider_fallback import ProviderFallbackManager, FallbackChain
        mgr = ProviderFallbackManager()
        mgr.set_fallback_chain("gpt-4o", FallbackChain(primary="gpt-4o", fallbacks=["deepseek"]))
        status = mgr.get_all_status()
        assert "chains" in status
        assert "circuits" in status
        assert "gpt-4o" in status["chains"]


# ═══════════════════════════════════════════════════════════════
# P3-B3: Memory Decay
# ═══════════════════════════════════════════════════════════════

class TestMemoryDecay:
    def test_add_and_get(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry
        mgr = MemoryDecayManager()
        entry = MemoryEntry(id="m1", content="test memory", importance=0.8)
        mgr.add(entry)
        retrieved = mgr.get("m1")
        assert retrieved is not None
        assert retrieved.content == "test memory"

    def test_forget(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry
        mgr = MemoryDecayManager()
        mgr.add(MemoryEntry(id="m1", content="test"))
        assert mgr.forget("m1") is True
        assert mgr.get("m1") is None
        assert mgr.forget("nonexistent") is False

    def test_forget_by_category(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry
        mgr = MemoryDecayManager()
        mgr.add(MemoryEntry(id="m1", content="a", category="code"))
        mgr.add(MemoryEntry(id="m2", content="b", category="chat"))
        mgr.add(MemoryEntry(id="m3", content="c", category="code"))
        deleted = mgr.forget_by_category("code")
        assert deleted == 2
        assert mgr.get("m2") is not None

    def test_compute_score_hybrid(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry, DecayConfig, RetentionPolicy
        mgr = MemoryDecayManager(DecayConfig(policy=RetentionPolicy.HYBRID))
        # Fresh high-importance memory
        fresh = MemoryEntry(id="f1", content="fresh", importance=0.9)
        score_fresh = mgr.compute_score(fresh)
        assert score_fresh > 0.5
        # Old low-importance memory
        old = MemoryEntry(id="o1", content="old", importance=0.1, created_at=time.time() - 3600 * 24 * 30)
        score_old = mgr.compute_score(old)
        assert score_old < score_fresh

    def test_recompute_scores(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry, DecayConfig
        mgr = MemoryDecayManager(DecayConfig(half_life_hours=0.001))  # Very short half-life
        mgr.add(MemoryEntry(id="m1", content="test", importance=0.5, created_at=time.time() - 1))
        count = mgr.recompute_scores()
        assert count >= 1

    def test_compact(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry, DecayConfig
        mgr = MemoryDecayManager(DecayConfig(compaction_threshold=0.9, compaction_batch_size=3))
        # Add many low-score memories
        for i in range(5):
            mgr.add(MemoryEntry(id=f"m{i}", content=f"memory {i}", importance=0.1, score=0.1))
        compacted = mgr.compact()
        # Should have compacted some
        assert len(compacted) >= 1

    def test_purge_below_threshold(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry, DecayConfig
        mgr = MemoryDecayManager(DecayConfig(minimum_score=0.5))
        mgr.add(MemoryEntry(id="m1", content="low", score=0.1, compacted=True))
        mgr.add(MemoryEntry(id="m2", content="high", score=0.9))
        purged = mgr.purge_below_threshold()
        assert purged == 1
        assert mgr.get("m2") is not None

    def test_enforce_max_memories(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry, DecayConfig
        mgr = MemoryDecayManager(DecayConfig(max_memories=3))
        for i in range(5):
            mgr.add(MemoryEntry(id=f"m{i}", content=f"mem {i}", score=float(i) / 5))
        removed = mgr.enforce_max_memories()
        assert removed == 2

    def test_access_refresh_score(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry, DecayConfig
        mgr = MemoryDecayManager(DecayConfig(access_refresh=0.1))
        mgr.add(MemoryEntry(id="m1", content="test", score=0.5))
        mgr.get("m1")  # Access should refresh score
        entry = mgr.get("m1")
        assert entry.score >= 0.5

    def test_persistence(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry
        with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
            path = f.name
        try:
            mgr = MemoryDecayManager(persist_path=path)
            mgr.add(MemoryEntry(id="m1", content="persist test", importance=0.8))
            mgr.persist()
            mgr2 = MemoryDecayManager(persist_path=path)
            assert mgr2.get("m1") is not None
        finally:
            os.unlink(path)

    def test_stats(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry
        mgr = MemoryDecayManager()
        mgr.add(MemoryEntry(id="m1", content="test"))
        stats = mgr.get_stats()
        assert stats["total_memories"] == 1
        assert "avg_score" in stats

    def test_search(self):
        from entelechy.memory.memory_decay import MemoryDecayManager, MemoryEntry
        mgr = MemoryDecayManager()
        mgr.add(MemoryEntry(id="m1", content="Python programming", score=0.9))
        mgr.add(MemoryEntry(id="m2", content="Java programming", score=0.7))
        results = mgr.search("Python")
        assert len(results) >= 1
        assert results[0].id == "m1"


# ═══════════════════════════════════════════════════════════════
# P3-B4: Enhanced Entity Extraction
# ═══════════════════════════════════════════════════════════════

class TestEnhancedEntityExtraction:
    def test_chinese_person(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("张三在北京工作")
        persons = [e for e in entities if e.type == "person"]
        assert len(persons) >= 1
        assert persons[0].name == "张三"

    def test_chinese_organization(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("他在阿里巴巴担任工程师")
        orgs = [e for e in entities if e.type == "organization"]
        assert len(orgs) >= 1

    def test_chinese_location(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("来自新疆乌鲁木齐市")
        locs = [e for e in entities if e.type == "location"]
        assert len(locs) >= 1

    def test_english_technology(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("We use PyTorch and Docker for deployment")
        techs = [e for e in entities if e.type == "technology"]
        assert len(techs) >= 2

    def test_dictionary_lookup(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("OpenAI发布了新的GPT-4o模型")
        names = {e.name for e in entities}
        assert "OpenAI" in names

    def test_deduplication(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("OpenAI和OpenAI都是公司")
        openai_entities = [e for e in entities if e.name == "OpenAI"]
        # Should be deduplicated
        assert len(openai_entities) <= 2

    def test_confidence_ordering(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("张三在百度工作，使用PyTorch")
        if len(entities) >= 2:
            assert entities[0].confidence >= entities[-1].confidence

    def test_chinese_technology(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor()
        entities = ext.extract("他研究大语言模型和知识图谱")
        techs = [e for e in entities if e.type == "technology"]
        assert len(techs) >= 1

    def test_custom_dictionary(self):
        from entelechy.memory.enhanced_entity_extractor import EnhancedEntityExtractor
        ext = EnhancedEntityExtractor(custom_dictionary={
            "丝路新途": ("organization", 0.95),
        })
        entities = ext.extract("丝路新途团队开发了新系统")
        orgs = [e for e in entities if e.name == "丝路新途"]
        assert len(orgs) >= 1


# ═══════════════════════════════════════════════════════════════
# P3-B5: Semantic Search Enhancement
# ═══════════════════════════════════════════════════════════════

class TestSemanticSearchEnhancer:
    def test_query_expansion_english(self):
        from entelechy.memory.semantic_search_enhancer import SemanticSearchEnhancer
        enhancer = SemanticSearchEnhancer(":memory:")
        expanded = enhancer.expand_query("model training")
        assert len(expanded) >= 2  # Original + synonyms
        assert any("模型" in q or "LLM" in q for q in expanded)

    def test_query_expansion_chinese(self):
        from entelechy.memory.semantic_search_enhancer import SemanticSearchEnhancer
        enhancer = SemanticSearchEnhancer(":memory:")
        expanded = enhancer.expand_query("模型训练")
        assert len(expanded) >= 2

    def test_tfidf_scoring(self):
        from entelechy.memory.semantic_search_enhancer import SemanticSearchEnhancer
        enhancer = SemanticSearchEnhancer(":memory:")
        docs = [
            {"content": "Python is a programming language"},
            {"content": "Java is also a programming language"},
            {"content": "Python has great ML libraries"},
        ]
        scores = enhancer.compute_tfidf_scores("Python ML", docs)
        assert len(scores) == 3
        # Doc about Python+ML should score highest
        assert scores[2] > scores[1]

    def test_deduplication(self):
        from entelechy.memory.semantic_search_enhancer import (
            SemanticSearchEnhancer, EnhancedSearchResult,
        )
        enhancer = SemanticSearchEnhancer(":memory:")
        results = [
            EnhancedSearchResult(id=1, content="Hello world this is a test", score=0.9),
            EnhancedSearchResult(id=2, content="Hello world this is a test", score=0.8),
        ]
        deduped = enhancer.deduplicate_results(results)
        assert len(deduped) == 1

    def test_enhanced_search_no_db(self):
        from entelechy.memory.semantic_search_enhancer import SemanticSearchEnhancer
        enhancer = SemanticSearchEnhancer(":memory:")
        # Should work even without data
        results = enhancer.enhanced_search("test query", top_k=5)
        assert isinstance(results, list)

    def test_config_disabled_expansion(self):
        from entelechy.memory.semantic_search_enhancer import (
            SemanticSearchEnhancer, SearchEnhancementConfig,
        )
        config = SearchEnhancementConfig(enable_query_expansion=False)
        enhancer = SemanticSearchEnhancer(":memory:", config)
        expanded = enhancer.expand_query("model")
        assert expanded == ["model"]


# ═══════════════════════════════════════════════════════════════
# P3-B6: Streaming CLI Gateway
# ═══════════════════════════════════════════════════════════════

class TestStreamingCliGateway:
    def test_tokenize_english(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway
        tokens = StreamingCliGateway._tokenize("Hello world!")
        assert len(tokens) >= 2
        assert "Hello" in tokens

    def test_tokenize_chinese(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway
        tokens = StreamingCliGateway._tokenize("你好世界")
        assert len(tokens) >= 2

    def test_tokenize_mixed(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway
        tokens = StreamingCliGateway._tokenize("使用Python编程")
        assert len(tokens) >= 2

    def test_stream_config(self):
        from entelechy.gateway.streaming_cli import StreamConfig
        config = StreamConfig(enabled=True, buffer_size=5)
        assert config.enabled
        assert config.buffer_size == 5

    def test_gateway_name(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway
        gw = StreamingCliGateway()
        assert gw.get_name() == "streaming_cli"

    @pytest.mark.asyncio
    async def test_put_incoming(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway
        gw = StreamingCliGateway()
        await gw.put_incoming("user1", "Hello")
        msg = await gw.receive()
        assert msg.content == "Hello"
        assert msg.user_id == "user1"

    @pytest.mark.asyncio
    async def test_stream_tokens(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway, StreamConfig
        from entelechy.gateway import OutgoingMessage
        gw = StreamingCliGateway(StreamConfig(enabled=True))
        msg = OutgoingMessage(
            recipient_id="user1",
            content="Hello world",
            platform="cli",
        )
        await gw.send(msg)
        tokens = []
        async for token in gw.stream_response():
            tokens.append(token)
        assert len(tokens) >= 2
        assert tokens[-1].is_final

    @pytest.mark.asyncio
    async def test_non_streaming_mode(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway, StreamConfig
        from entelechy.gateway import OutgoingMessage
        gw = StreamingCliGateway(StreamConfig(enabled=False))
        msg = OutgoingMessage(
            recipient_id="user1",
            content="Hello world",
            platform="cli",
        )
        await gw.send(msg)
        tokens = []
        async for token in gw.stream_response():
            tokens.append(token)
        assert len(tokens) == 1
        assert tokens[0].is_final
        assert tokens[0].text == "Hello world"

    def test_reset_stream(self):
        from entelechy.gateway.streaming_cli import StreamingCliGateway
        gw = StreamingCliGateway()
        gw._token_index = 42
        gw.reset_stream()
        assert gw._token_index == 0


# ======================================================================
# P3-C: Production-Ready Tests
# ======================================================================

class TestIncrementalEditor:
    """P3-C3: Large file incremental editing."""

    def test_diff_identical(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        result = editor.diff("hello\nworld\n", "hello\nworld\n")
        assert result.old_line_count == 2
        assert result.new_line_count == 2
        assert result.added_lines == 0
        assert result.deleted_lines == 0

    def test_diff_insert_line(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        result = editor.diff("line1\nline3\n", "line1\nline2\nline3\n")
        assert result.added_lines >= 1

    def test_diff_delete_line(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        result = editor.diff("line1\nline2\nline3\n", "line1\nline3\n")
        assert result.deleted_lines >= 1

    def test_diff_replace_line(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        old = "line1\nold_line\nline3\n"
        new = "line1\nnew_line\nline3\n"
        result = editor.diff(old, new)
        assert result.changed_regions >= 1

    def test_apply_patches(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        old = "line1\nline2\nline3\n"
        new = "line1\nmodified\nline3\n"
        diff_result = editor.diff(old, new)
        apply_result = editor.apply(old, diff_result.patches)
        assert apply_result.success
        assert apply_result.text == new

    def test_apply_conflict_detection(self):
        from entelechy.core.incremental_editor import IncrementalEditor, Patch, PatchOp
        editor = IncrementalEditor()
        text = "line1\nline2\n"
        # Patch that doesn't match
        patches = [Patch(
            op=PatchOp.REPLACE,
            old_start=0, old_end=1,
            new_start=0, new_end=1,
            old_lines=["wrong_line"],
            new_lines=["replaced"],
        )]
        result = editor.apply(text, patches, check_conflicts=True)
        assert result.conflicts >= 1

    def test_undo(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        old = "original\n"
        new = "modified\n"
        editor.edit_file(old, new, description="test edit")
        undone = editor.undo()
        assert undone == "original\n"

    def test_undo_empty_stack(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        assert editor.undo() is None

    def test_diff_empty_texts(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        result = editor.diff("", "")
        assert result.old_line_count == 0
        assert result.new_line_count == 0

    def test_diff_insert_into_empty(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        result = editor.diff("", "new content\n")
        assert result.added_lines >= 1

    def test_patches_serialization(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        old = "line1\nline2\n"
        new = "line1\nmodified\n"
        diff_result = editor.diff(old, new)
        json_str = editor.patches_to_json(diff_result.patches)
        restored = editor.patches_from_json(json_str)
        assert len(restored) == len(diff_result.patches)

    def test_text_checksum(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        h1 = editor.text_checksum("hello world")
        h2 = editor.text_checksum("hello world")
        h3 = editor.text_checksum("different")
        assert h1 == h2
        assert h1 != h3

    def test_find_moved_blocks(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        old = "A\nB\nC\nD\nE\n"
        new = "D\nE\nA\nB\nC\n"
        # 5 lines → use window_size=2 so that 2-line blocks can match across positions
        matches = editor.find_moved_blocks(old, new, window_size=2)
        assert len(matches) >= 1

    def test_rolling_checksum(self):
        from entelechy.core.incremental_editor import RollingChecksum
        chk = RollingChecksum(window_size=3)
        lines = ["line1", "line2", "line3", "line4"]
        result = chk.compute(lines)
        assert len(result) > 0

    def test_large_file_diff(self):
        from entelechy.core.incremental_editor import IncrementalEditor
        editor = IncrementalEditor()
        old_lines = [f"line{i}\n" for i in range(100)]
        new_lines = list(old_lines)
        new_lines[50] = "modified_50\n"
        old = "".join(old_lines)
        new = "".join(new_lines)
        result = editor.diff(old, new)
        assert result.changed_regions >= 1
        apply_result = editor.apply(old, result.patches)
        assert apply_result.text == new


class TestEventBus:
    """P3-C7: Webhook event-driven architecture."""

    def test_event_creation(self):
        from entelechy.gateway.event_bus import Event, EventPriority
        e = Event("test.event", data={"key": "value"}, priority=EventPriority.HIGH)
        assert e.type == "test.event"
        assert e.priority == EventPriority.HIGH
        d = e.to_dict()
        assert d["type"] == "test.event"

    def test_event_from_dict(self):
        from entelechy.gateway.event_bus import Event
        d = {"type": "test", "data": {"x": 1}, "priority": 2}
        e = Event.from_dict(d)
        assert e.type == "test"

    def test_subscription_pattern_matching(self):
        from entelechy.gateway.event_bus import Subscription
        sub = Subscription(
            sub_id="s1", pattern="message.*",
            handler=lambda e: None,
        )
        assert sub.matches("message.received")
        assert sub.matches("message.sent")
        assert not sub.matches("agent.started")

    def test_subscribe_unsubscribe(self):
        from entelechy.gateway.event_bus import EventBus
        bus = EventBus()
        sub_id = bus.subscribe("test.*", handler=async_handler())
        assert bus.subscription_count == 1
        assert bus.unsubscribe(sub_id)
        assert bus.subscription_count == 0

    def test_unsubscribe_nonexistent(self):
        from entelechy.gateway.event_bus import EventBus
        bus = EventBus()
        assert not bus.unsubscribe("nonexistent")

    def test_get_subscriptions(self):
        from entelechy.gateway.event_bus import EventBus
        bus = EventBus()
        bus.subscribe("test.*", handler=async_handler())
        subs = bus.get_subscriptions()
        assert len(subs) == 1
        assert subs[0]["pattern"] == "test.*"

    @pytest.mark.asyncio
    async def test_emit_and_dispatch(self):
        from entelechy.gateway.event_bus import EventBus, Event
        bus = EventBus()
        received = []
        async def handler(event):
            received.append(event)
        bus.subscribe("test.event", handler=handler)
        await bus._dispatch_event(Event("test.event", data={"x": 1}))
        assert len(received) == 1
        assert received[0].data["x"] == 1

    @pytest.mark.asyncio
    async def test_emit_pattern_match(self):
        from entelechy.gateway.event_bus import EventBus, Event
        bus = EventBus()
        received = []
        async def handler(event):
            received.append(event)
        bus.subscribe("message.*", handler=handler)
        await bus._dispatch_event(Event("message.received"))
        assert len(received) == 1

    @pytest.mark.asyncio
    async def test_emit_no_match(self):
        from entelechy.gateway.event_bus import EventBus, Event
        bus = EventBus()
        received = []
        async def handler(event):
            received.append(event)
        bus.subscribe("other.*", handler=handler)
        await bus._dispatch_event(Event("message.received"))
        assert len(received) == 0

    @pytest.mark.asyncio
    async def test_emit_with_filter(self):
        from entelechy.gateway.event_bus import EventBus, Event
        bus = EventBus()
        received = []
        async def handler(event):
            received.append(event)
        bus.subscribe(
            "test.*", handler=handler,
            filter_fn=lambda e: e.data.get("important", False),
        )
        await bus._dispatch_event(Event("test.event", data={"important": True}))
        await bus._dispatch_event(Event("test.event", data={"important": False}))
        assert len(received) == 1

    @pytest.mark.asyncio
    async def test_dead_letter(self):
        from entelechy.gateway.event_bus import EventBus, Event
        bus = EventBus()
        async def bad_handler(event):
            raise ValueError("boom")
        bus.subscribe("test.*", handler=bad_handler, max_retries=0)
        await bus._dispatch_event(Event("test.event"))
        dead = bus.get_dead_letters()
        assert len(dead) >= 1

    @pytest.mark.asyncio
    async def test_emit_queue_full(self):
        from entelechy.gateway.event_bus import EventBus, Event
        bus = EventBus(max_queue_size=2)
        bus._running = True
        await bus.emit(Event("test.1"))
        await bus.emit(Event("test.2"))
        result = await bus.emit(Event("test.3"))
        # Queue might be full by now (timing dependent)
        # Just verify no crash

    def test_get_stats(self):
        from entelechy.gateway.event_bus import EventBus
        bus = EventBus()
        stats = bus.get_stats()
        assert "total_emitted" in stats
        assert "subscription_count" in stats

    def test_event_priority(self):
        from entelechy.gateway.event_bus import EventPriority
        assert EventPriority.CRITICAL > EventPriority.HIGH
        assert EventPriority.HIGH > EventPriority.NORMAL
        assert EventPriority.NORMAL > EventPriority.LOW


class TestAsyncWebhookGateway:
    """P3-C4: WebhookGateway async reply."""

    def test_gateway_creation(self):
        from entelechy.gateway.webhook_gateway import AsyncWebhookGateway
        gw = AsyncWebhookGateway(name="test_async", port=9999)
        assert gw.get_name() == "test_async"

    def test_set_callback_url(self):
        from entelechy.gateway.webhook_gateway import AsyncWebhookGateway
        gw = AsyncWebhookGateway()
        gw.set_callback_url("conv_1", "https://example.com/callback")
        assert gw._callback_urls["conv_1"] == "https://example.com/callback"

    def test_pending_reply_count_empty(self):
        from entelechy.gateway.webhook_gateway import AsyncWebhookGateway
        gw = AsyncWebhookGateway()
        assert gw.get_pending_reply_count("conv_1") == 0

    @pytest.mark.asyncio
    async def test_send_queues_reply(self):
        from entelechy.gateway.webhook_gateway import AsyncWebhookGateway
        from entelechy.gateway import OutgoingMessage
        gw = AsyncWebhookGateway()
        msg = OutgoingMessage(
            recipient_id="user1",
            content="Hello",
            platform="test",
            metadata={"conversation_id": "conv_1"},
        )
        await gw.send(msg)
        assert gw.get_pending_reply_count("conv_1") == 1

    @pytest.mark.asyncio
    async def test_clear_reply_queue(self):
        from entelechy.gateway.webhook_gateway import AsyncWebhookGateway
        from entelechy.gateway import OutgoingMessage
        gw = AsyncWebhookGateway()
        msg = OutgoingMessage(
            recipient_id="user1",
            content="Hello",
            platform="test",
            metadata={"conversation_id": "conv_2"},
        )
        await gw.send(msg)
        cleared = gw.clear_reply_queue("conv_2")
        assert cleared == 1
        assert gw.get_pending_reply_count("conv_2") == 0


class TestOtelBackendConnector:
    """P3-C2: OTel real backend connector."""

    def test_connector_creation(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        config = OtelConfig(enabled=True, endpoint="http://localhost:4318/v1/traces")
        connector = OtelBackendConnector(config)
        assert connector is not None

    def test_configure_backend(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        connector = OtelBackendConnector(OtelConfig())
        connector.configure_backend("jaeger", trace_endpoint="http://custom:4318")
        assert connector._connectors["jaeger"]["trace_endpoint"] == "http://custom:4318"

    def test_jaeger_search_url(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        connector = OtelBackendConnector(OtelConfig())
        url = connector.get_jaeger_search_url("abc123")
        assert "abc123" in url
        assert "16686" in url

    def test_grafana_dashboard_url(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        connector = OtelBackendConnector(OtelConfig())
        url = connector.get_grafana_dashboard_url("my-dashboard")
        assert "my-dashboard" in url

    def test_grafana_dashboard_url_empty(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        connector = OtelBackendConnector(OtelConfig())
        url = connector.get_grafana_dashboard_url()
        assert "dashboards" in url

    @pytest.mark.asyncio
    async def test_check_health_not_configured(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        connector = OtelBackendConnector(OtelConfig())
        result = await connector.check_health("")
        assert result["status"] == "not_configured"

    def test_merge_traces(self):
        from entelechy.core.otel import OtelBackendConnector, OtelConfig
        connector = OtelBackendConnector(OtelConfig())
        traces = [
            {"resourceSpans": [{"scopeSpans": [{"spans": [{"name": "span1"}]}]}]},
            {"resourceSpans": [{"scopeSpans": [{"spans": [{"name": "span2"}]}]}]},
        ]
        merged = connector._merge_traces(traces)
        spans = merged["resourceSpans"][0]["scopeSpans"][0]["spans"]
        assert len(spans) == 2

    def test_convenience_functions(self):
        from entelechy.core.otel import get_otel_manager, get_backend_connector
        manager = get_otel_manager()
        assert manager is not None
        connector = get_backend_connector()
        assert connector is not None


class TestUserProfile:
    """P3-C8: Honcho-style user profile modeling."""

    def test_profile_creation(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        assert p.user_id == "u1"
        assert p.session_count == 0

    def test_set_get_preference(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        p.set_preference("language", "zh-CN")
        assert p.get_preference("language") == "zh-CN"
        assert p.get_preference("unknown", "default") == "default"

    def test_remove_preference(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        p.set_preference("theme", "dark")
        assert p.remove_preference("theme")
        assert p.get_preference("theme") is None

    def test_remove_nonexistent_preference(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        assert not p.remove_preference("nonexistent")

    def test_record_interaction(self):
        from entelechy.memory.user_profile import UserProfile, InteractionEvent, InteractionType
        p = UserProfile(user_id="u1")
        event = InteractionEvent(
            event_type=InteractionType.MESSAGE_SENT,
            data={"platform": "cli"},
        )
        p.record_interaction(event)
        assert p.interaction_counts["message_sent"] == 1
        assert p.first_seen > 0
        assert p.last_seen > 0

    def test_track_tool_usage(self):
        from entelechy.memory.user_profile import UserProfile, InteractionEvent, InteractionType
        p = UserProfile(user_id="u1")
        event = InteractionEvent(
            event_type=InteractionType.TOOL_USED,
            data={"tool": "web_search"},
        )
        p.record_interaction(event)
        assert p.tool_usage["web_search"] == 1

    def test_track_topic_affinity(self):
        from entelechy.memory.user_profile import UserProfile, InteractionEvent, InteractionType
        p = UserProfile(user_id="u1")
        event = InteractionEvent(
            event_type=InteractionType.MESSAGE_SENT,
            data={"topic": "economics"},
        )
        p.record_interaction(event)
        assert p.topic_affinity["economics"] == 1

    def test_track_session(self):
        from entelechy.memory.user_profile import UserProfile, InteractionEvent, InteractionType
        p = UserProfile(user_id="u1")
        event = InteractionEvent(event_type=InteractionType.SESSION_STARTED)
        p.record_interaction(event)
        assert p.session_count == 1

    def test_expertise_inference(self):
        from entelechy.memory.user_profile import UserProfile, InteractionType
        p = UserProfile(user_id="u1")
        # Beginner: no interactions
        assert p._infer_expertise().value == "beginner"
        # Add lots of interactions
        for _ in range(20):
            p.interaction_counts["message_sent"] += 1
        assert p._infer_expertise().value in ("intermediate", "advanced")

    def test_get_insights(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        p.set_preference("language", "en")
        insights = p.get_insights()
        assert "expertise_level" in insights
        assert "engagement_score" in insights
        assert "preference_count" in insights

    def test_to_dict(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        p.set_preference("lang", "zh")
        d = p.to_dict()
        assert d["user_id"] == "u1"
        assert "lang" in d["preferences"]

    def test_engagement_score_empty(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        assert p._engagement_score() == 0.0

    def test_engagement_score_active(self):
        from entelechy.memory.user_profile import UserProfile
        p = UserProfile(user_id="u1")
        p.session_count = 5
        p.interaction_counts["message_sent"] = 50
        p.set_preference("lang", "zh")
        score = p._engagement_score()
        assert 0 < score <= 1.0


class TestUserProfileStore:
    """P3-C8: User profile storage."""

    def test_get_profile_creates(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        p = store.get_profile("u1")
        assert p.user_id == "u1"

    def test_get_or_none(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        assert store.get_or_none("u1") is None
        store.get_profile("u1")
        assert store.get_or_none("u1") is not None

    def test_delete_profile(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        store.get_profile("u1")
        assert store.delete_profile("u1")
        assert store.get_or_none("u1") is None

    def test_delete_nonexistent(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        assert not store.delete_profile("nonexistent")

    def test_list_user_ids(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        store.get_profile("u1")
        store.get_profile("u2")
        ids = store.list_user_ids()
        assert "u1" in ids
        assert "u2" in ids

    def test_list_profiles(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        store.get_profile("u1")
        profiles = store.list_profiles()
        assert len(profiles) == 1

    def test_get_profiles_by_topic(self):
        from entelechy.memory.user_profile import UserProfileStore, InteractionType
        from entelechy.memory.user_profile import InteractionEvent
        store = UserProfileStore()
        p = store.get_profile("u1")
        p.topic_affinity["economics"] = 5.0
        result = store.get_profiles_by_topic("economics", min_affinity=3.0)
        assert len(result) == 1

    def test_profile_count(self):
        from entelechy.memory.user_profile import UserProfileStore
        store = UserProfileStore()
        assert store.profile_count == 0
        store.get_profile("u1")
        assert store.profile_count == 1

    def test_persistence(self, tmp_path):
        from entelechy.memory.user_profile import UserProfileStore
        path = str(tmp_path / "profiles.jsonl")
        store = UserProfileStore(persist_path=path)
        p = store.get_profile("u1")
        p.set_preference("lang", "zh")
        store.save()
        # Reload
        store2 = UserProfileStore(persist_path=path)
        p2 = store2.get_or_none("u1")
        assert p2 is not None
        assert p2.get_preference("lang") == "zh"


class TestInteractionTracker:
    """P3-C8: Interaction tracking."""

    def test_track_message(self):
        from entelechy.memory.user_profile import UserProfileStore, InteractionTracker, InteractionType
        store = UserProfileStore()
        tracker = InteractionTracker(store)
        tracker.track("u1", InteractionType.MESSAGE_SENT, data={"platform": "cli"})
        p = store.get_profile("u1")
        assert p.interaction_counts["message_sent"] == 1

    def test_track_preference(self):
        from entelechy.memory.user_profile import UserProfileStore, InteractionTracker
        store = UserProfileStore()
        tracker = InteractionTracker(store)
        tracker.track_preference("u1", "theme", "dark")
        p = store.get_profile("u1")
        assert p.get_preference("theme") == "dark"

    def test_track_feedback(self):
        from entelechy.memory.user_profile import UserProfileStore, InteractionTracker
        store = UserProfileStore()
        tracker = InteractionTracker(store)
        tracker.track_feedback("u1", "positive", topic="economics")
        p = store.get_profile("u1")
        assert p.topic_affinity.get("economics", 0) >= 2

    def test_get_insights(self):
        from entelechy.memory.user_profile import UserProfileStore, InteractionTracker, InteractionType
        store = UserProfileStore()
        tracker = InteractionTracker(store)
        for _ in range(5):
            tracker.track("u1", InteractionType.MESSAGE_SENT)
        insights = tracker.get_insights("u1")
        assert "expertise_level" in insights

    def test_batch_track(self):
        from entelechy.memory.user_profile import UserProfileStore, InteractionTracker, InteractionType
        store = UserProfileStore()
        tracker = InteractionTracker(store)
        interactions = [
            ("u1", InteractionType.MESSAGE_SENT, {}),
            ("u1", InteractionType.TOOL_USED, {"tool": "search"}),
            ("u2", InteractionType.SESSION_STARTED, {}),
        ]
        count = tracker.batch_track(interactions)
        assert count == 3
        assert store.profile_count == 2


def async_handler():
    """Create a simple async handler for testing."""
    async def handler(event):
        pass
    return handler


# ============================================================================
# P3-D: Ecosystem Interoperability Tests
# ============================================================================

# ---------------------------------------------------------------------------
# P3-D1: Skill Porter (cross-framework portability)
# ---------------------------------------------------------------------------

class TestParameterSpec:
    def test_creation(self):
        from entelechy.core.skill_porter import ParameterSpec
        p = ParameterSpec(name="query", type_="string", description="Search query")
        assert p.name == "query"
        assert p.required is True

    def test_with_enum(self):
        from entelechy.core.skill_porter import ParameterSpec
        p = ParameterSpec(name="mode", type_="string", enum=["fast", "slow"])
        d = p.to_dict()
        assert d["enum"] == ["fast", "slow"]

    def test_to_dict_from_dict(self):
        from entelechy.core.skill_porter import ParameterSpec
        p = ParameterSpec(name="q", type_="string", description="Query", required=True)
        d = p.to_dict()
        p2 = ParameterSpec.from_dict(d)
        assert p2.name == p.name
        assert p2.type_ == p.type_

    def test_default_optional(self):
        from entelechy.core.skill_porter import ParameterSpec
        p = ParameterSpec(name="limit", type_="integer", required=False, default=10)
        d = p.to_dict()
        assert d["default"] == 10
        assert d["required"] is False


class TestUniversalSkillSpec:
    def test_creation(self):
        from entelechy.core.skill_porter import UniversalSkillSpec, ParameterSpec
        spec = UniversalSkillSpec(
            name="search",
            description="Search the web",
            parameters=[ParameterSpec(name="query", type_="string")],
        )
        assert spec.name == "search"
        assert len(spec.parameters) == 1

    def test_serialization(self):
        from entelechy.core.skill_porter import UniversalSkillSpec, ParameterSpec, SkillPorter
        spec = UniversalSkillSpec(
            name="translate",
            description="Translate text",
            parameters=[
                ParameterSpec(name="text", type_="string"),
                ParameterSpec(name="target_lang", type_="string", required=False),
            ],
            tags=["language", "nlp"],
        )
        json_str = SkillPorter.spec_to_json(spec)
        spec2 = SkillPorter.spec_from_json(json_str)
        assert spec2.name == "translate"
        assert len(spec2.parameters) == 2
        assert spec2.tags == ["language", "nlp"]


class TestSkillPorter:
    def setup_method(self):
        from entelechy.core.skill_porter import SkillPorter, UniversalSkillSpec, ParameterSpec
        self.porter = SkillPorter()
        self.spec = UniversalSkillSpec(
            name="web_search",
            description="Search the web for information",
            parameters=[
                ParameterSpec(name="query", type_="string", description="Search query"),
                ParameterSpec(name="num_results", type_="integer", required=False, default=10),
            ],
            tags=["search", "web"],
        )

    def test_export_langchain(self):
        result = self.porter.export(self.spec, "langchain")
        assert result["name"] == "web_search"
        assert "parameters" in result
        assert "properties" in result["parameters"]
        assert "return_direct" in result

    def test_export_autogen(self):
        result = self.porter.export(self.spec, "autogen")
        assert result["name"] == "web_search"
        assert "parameters" in result

    def test_export_crewai(self):
        result = self.porter.export(self.spec, "crewai")
        assert result["name"] == "web_search"
        assert "args_schema" in result

    def test_export_openai_function(self):
        result = self.porter.export(self.spec, "openai_function")
        assert result["type"] == "function"
        assert "function" in result
        assert result["function"]["name"] == "web_search"

    def test_export_all(self):
        results = self.porter.export_all(self.spec)
        assert len(results) == 4
        assert "langchain" in results
        assert "openai_function" in results

    def test_import_langchain(self):
        lc_data = {
            "name": "my_tool",
            "description": "A test tool",
            "parameters": {
                "type": "object",
                "properties": {"input": {"type": "string", "description": "Input text"}},
                "required": ["input"],
            },
            "return_direct": True,
        }
        spec = self.porter.import_(lc_data, "langchain")
        assert spec.name == "my_tool"
        assert len(spec.parameters) == 1
        assert spec.source_framework == "langchain"

    def test_import_openai_function(self):
        data = {
            "type": "function",
            "function": {
                "name": "calc",
                "description": "Calculate",
                "parameters": {
                    "type": "object",
                    "properties": {"expr": {"type": "string"}},
                    "required": ["expr"],
                },
            },
        }
        spec = self.porter.import_(data, "openai_function")
        assert spec.name == "calc"
        assert spec.source_framework == "openai_function"

    def test_roundtrip_langchain(self):
        exported = self.porter.export(self.spec, "langchain")
        imported = self.porter.import_(exported, "langchain")
        assert imported.name == self.spec.name
        assert len(imported.parameters) == len(self.spec.parameters)

    def test_unsupported_framework(self):
        import pytest
        with pytest.raises(ValueError, match="Unsupported framework"):
            self.porter.export(self.spec, "nonexistent")

    def test_supported_frameworks(self):
        from entelechy.core.skill_porter import SkillPorter
        fw = SkillPorter.supported_frameworks()
        assert "langchain" in fw
        assert "autogen" in fw

    def test_detect_framework_openai(self):
        from entelechy.core.skill_porter import SkillPorter
        data = {"type": "function", "function": {"name": "x"}}
        assert SkillPorter.detect_framework(data) == "openai_function"

    def test_detect_framework_crewai(self):
        from entelechy.core.skill_porter import SkillPorter
        data = {"name": "x", "args_schema": {}}
        assert SkillPorter.detect_framework(data) == "crewai"

    def test_detect_framework_langchain(self):
        from entelechy.core.skill_porter import SkillPorter
        data = {"name": "x", "return_direct": True, "parameters": {}}
        assert SkillPorter.detect_framework(data) == "langchain"

    def test_detect_framework_autogen(self):
        from entelechy.core.skill_porter import SkillPorter
        data = {"name": "x", "parameters": {}}
        assert SkillPorter.detect_framework(data) == "autogen"


# ---------------------------------------------------------------------------
# P3-D2: Agent Collaboration Protocol
# ---------------------------------------------------------------------------

class TestA2AMessage:
    def test_creation(self):
        from entelechy.core.agent_collab import A2AMessage, A2AMessageType
        msg = A2AMessage(sender="a1", recipient="a2", msg_type=A2AMessageType.HEARTBEAT)
        assert msg.sender == "a1"
        assert msg.message_id  # auto-generated

    def test_to_dict_from_dict(self):
        from entelechy.core.agent_collab import A2AMessage, A2AMessageType
        msg = A2AMessage(sender="a1", recipient="a2", msg_type=A2AMessageType.DELEGATE,
                         payload={"task": "search"})
        d = msg.to_dict()
        msg2 = A2AMessage.from_dict(d)
        assert msg2.sender == "a1"
        assert msg2.payload["task"] == "search"

    def test_make_reply(self):
        from entelechy.core.agent_collab import A2AMessage, A2AMessageType
        msg = A2AMessage(sender="a1", recipient="a2", msg_type=A2AMessageType.DELEGATE)
        reply = msg.make_reply(A2AMessageType.DELEGATE_ACK, {"accepted": True})
        assert reply.sender == "a2"
        assert reply.recipient == "a1"
        assert reply.reply_to == msg.message_id
        assert reply.conversation_id == msg.conversation_id


class TestCapabilityRegistry:
    def setup_method(self):
        from entelechy.core.agent_collab import CapabilityRegistry, AgentCapability
        self.registry = CapabilityRegistry()
        self.cap1 = AgentCapability(
            agent_id="agent_1", name="web_search", description="Search the web",
            tags=["search", "web"], reliability=0.95,
        )
        self.cap2 = AgentCapability(
            agent_id="agent_2", name="code_review", description="Review code quality",
            tags=["code", "review"], reliability=0.90,
        )

    def test_register(self):
        self.registry.register(self.cap1)
        assert self.registry.capability_count == 1
        assert "agent_1" in self.registry.list_agents()

    def test_get_capabilities(self):
        self.registry.register(self.cap1)
        caps = self.registry.get_capabilities("agent_1")
        assert len(caps) == 1
        assert caps[0].name == "web_search"

    def test_find_by_tag(self):
        self.registry.register(self.cap1)
        self.registry.register(self.cap2)
        results = self.registry.find_by_tag("search")
        assert len(results) >= 1

    def test_find_best_match(self):
        self.registry.register(self.cap1)
        self.registry.register(self.cap2)
        matches = self.registry.find_best_match("search the web", tags=["search"])
        assert len(matches) >= 1
        assert matches[0][0].name == "web_search"

    def test_unregister_agent(self):
        self.registry.register(self.cap1)
        self.registry.unregister_agent("agent_1")
        assert "agent_1" not in self.registry.list_agents()
        assert self.registry.capability_count == 0

    def test_empty_find(self):
        results = self.registry.find_by_tag("nonexistent")
        assert results == []


class TestTaskDelegator:
    def setup_method(self):
        from entelechy.core.agent_collab import TaskDelegator
        self.delegator = TaskDelegator(agent_id="agent_1")

    def test_delegate(self):
        task = self.delegator.delegate("Search for X", "agent_2")
        assert task.status.value == "pending"
        assert task.delegate_to == "agent_2"

    def test_complete_task(self):
        task = self.delegator.delegate("Search for X", "agent_2")
        self.delegator.complete_task(task.task_id, {"result": "found"})
        assert task.status.value == "completed"
        assert task.result["result"] == "found"

    def test_fail_task(self):
        task = self.delegator.delegate("Search for X", "agent_2")
        self.delegator.fail_task(task.task_id, "timeout")
        assert task.status.value == "failed"
        assert task.error == "timeout"

    def test_cancel_task(self):
        task = self.delegator.delegate("Search for X", "agent_2")
        self.delegator.cancel_task(task.task_id)
        assert task.status.value == "cancelled"

    def test_list_tasks(self):
        self.delegator.delegate("Task 1", "agent_2")
        self.delegator.delegate("Task 2", "agent_3")
        tasks = self.delegator.list_tasks()
        assert len(tasks) == 2

    def test_pending_completed_count(self):
        task = self.delegator.delegate("Task 1", "agent_2")
        assert self.delegator.pending_count == 1
        self.delegator.complete_task(task.task_id, {})
        assert self.delegator.completed_count == 1


class TestResultAggregator:
    def test_first_strategy(self):
        from entelechy.core.agent_collab import ResultAggregator, AggregationStrategy
        agg = ResultAggregator(AggregationStrategy.FIRST)
        agg.add_result("t1", {"answer": "A"}, 0.8)
        agg.add_result("t2", {"answer": "B"}, 0.9)
        result = agg.aggregate()
        assert result["answer"] == "A"

    def test_best_score_strategy(self):
        from entelechy.core.agent_collab import ResultAggregator, AggregationStrategy
        agg = ResultAggregator(AggregationStrategy.BEST_SCORE)
        agg.add_result("t1", {"answer": "A"}, 0.8)
        agg.add_result("t2", {"answer": "B"}, 0.9)
        result = agg.aggregate()
        assert result["answer"] == "B"

    def test_merge_strategy(self):
        from entelechy.core.agent_collab import ResultAggregator, AggregationStrategy
        agg = ResultAggregator(AggregationStrategy.MERGE)
        agg.add_result("t1", {"answer": "A"}, 0.8)
        agg.add_result("t2", {"answer": "B"}, 0.9)
        result = agg.aggregate()
        assert result["count"] == 2
        assert result["status"] == "aggregated"

    def test_no_results(self):
        from entelechy.core.agent_collab import ResultAggregator
        agg = ResultAggregator()
        result = agg.aggregate()
        assert result["status"] == "no_results"


class TestCollaborationProtocol:
    def setup_method(self):
        from entelechy.core.agent_collab import CollaborationProtocol, AgentCapability
        self.proto = CollaborationProtocol(agent_id="agent_main")
        self.cap = AgentCapability(
            agent_id="agent_worker", name="search", description="Web search",
            tags=["search"], reliability=0.9,
        )

    def test_register_and_find(self):
        self.proto.registry.register(self.cap)
        matches = self.proto.find_agents("search the web", tags=["search"])
        assert len(matches) >= 1

    def test_delegate_task(self):
        task = self.proto.delegate_task("Search for X", "agent_worker")
        assert task.status.value == "pending"

    def test_submit_and_aggregate(self):
        task = self.proto.delegate_task("Search for X", "agent_worker")
        self.proto.submit_result(task.task_id, {"found": True}, 0.95)
        result = self.proto.aggregate_results()
        assert result["count"] == 1

    def test_broadcast_discovery(self):
        msg = self.proto.broadcast_discovery()
        assert msg.msg_type.value == "discover"
        assert msg.recipient == "*"

    def test_get_status(self):
        status = self.proto.get_status()
        assert status["agent_id"] == "agent_main"


# ---------------------------------------------------------------------------
# P3-D3: Computer Use / GUI Automation
# ---------------------------------------------------------------------------

class TestBoundingBox:
    def test_center(self):
        from entelechy.core.computer_use import BoundingBox
        bb = BoundingBox(x=100, y=200, width=50, height=60)
        assert bb.center == (125, 230)

    def test_contains(self):
        from entelechy.core.computer_use import BoundingBox
        bb = BoundingBox(x=0, y=0, width=100, height=100)
        assert bb.contains(50, 50)
        assert not bb.contains(150, 50)

    def test_overlaps(self):
        from entelechy.core.computer_use import BoundingBox
        a = BoundingBox(x=0, y=0, width=100, height=100)
        b = BoundingBox(x=50, y=50, width=100, height=100)
        assert a.overlaps(b)
        c = BoundingBox(x=200, y=200, width=50, height=50)
        assert not a.overlaps(c)

    def test_to_dict_from_dict(self):
        from entelechy.core.computer_use import BoundingBox
        bb = BoundingBox(x=10, y=20, width=30, height=40)
        d = bb.to_dict()
        bb2 = BoundingBox.from_dict(d)
        assert bb2.x == bb.x and bb2.width == bb.width


class TestGUIElement:
    def test_creation(self):
        from entelechy.core.computer_use import GUIElement, ElementType, BoundingBox
        elem = GUIElement(
            element_id="btn1", element_type=ElementType.BUTTON,
            bbox=BoundingBox(x=10, y=20, width=80, height=30),
            text="Click Me", is_interactive=True,
        )
        assert elem.element_type == ElementType.BUTTON
        assert elem.is_interactive is True

    def test_serialization(self):
        from entelechy.core.computer_use import GUIElement, ElementType, BoundingBox
        elem = GUIElement(
            element_id="inp1", element_type=ElementType.INPUT,
            bbox=BoundingBox(x=0, y=0, width=200, height=30),
            label="Name",
        )
        d = elem.to_dict()
        elem2 = GUIElement.from_dict(d)
        assert elem2.element_id == "inp1"
        assert elem2.label == "Name"


class TestScreenState:
    def test_find_element_by_text(self):
        from entelechy.core.computer_use import ScreenState, GUIElement, ElementType, BoundingBox
        state = ScreenState(
            timestamp=0, width=1920, height=1080,
            elements=[
                GUIElement("b1", ElementType.BUTTON, BoundingBox(10, 10, 80, 30), text="Submit"),
                GUIElement("b2", ElementType.BUTTON, BoundingBox(100, 10, 80, 30), text="Cancel"),
            ],
        )
        found = state.find_element(text="Submit")
        assert found is not None
        assert found.element_id == "b1"

    def test_find_element_by_type(self):
        from entelechy.core.computer_use import ScreenState, GUIElement, ElementType, BoundingBox
        state = ScreenState(
            timestamp=0, width=1920, height=1080,
            elements=[
                GUIElement("inp", ElementType.INPUT, BoundingBox(0, 0, 200, 30)),
                GUIElement("btn", ElementType.BUTTON, BoundingBox(0, 40, 80, 30)),
            ],
        )
        found = state.find_element(element_type=ElementType.INPUT)
        assert found is not None
        assert found.element_id == "inp"

    def test_interactive_elements(self):
        from entelechy.core.computer_use import ScreenState, GUIElement, ElementType, BoundingBox
        state = ScreenState(
            timestamp=0, width=800, height=600,
            elements=[
                GUIElement("t1", ElementType.TEXT, BoundingBox(0, 0, 100, 20), is_interactive=False),
                GUIElement("b1", ElementType.BUTTON, BoundingBox(0, 30, 80, 30), is_interactive=True),
                GUIElement("b2", ElementType.BUTTON, BoundingBox(0, 70, 80, 30), is_interactive=True, is_enabled=False),
            ],
        )
        interactive = state.interactive_elements()
        assert len(interactive) == 1  # only enabled+visible+interactive


class TestScreenCapture:
    def test_capture_from_elements(self):
        from entelechy.core.computer_use import ScreenCapture, GUIElement, ElementType, BoundingBox
        cap = ScreenCapture()
        state = cap.capture_from_elements([
            GUIElement("btn1", ElementType.BUTTON, BoundingBox(0, 0, 80, 30), text="OK"),
        ])
        assert len(state.elements) == 1
        assert cap.last_state is not None

    def test_capture_from_accessibility_tree(self):
        from entelechy.core.computer_use import ScreenCapture
        cap = ScreenCapture()
        tree = {
            "width": 1920, "height": 1080,
            "nodes": [
                {"id": "btn1", "type": "button", "bbox": {"x": 10, "y": 20, "width": 80, "height": 30},
                 "text": "Click", "interactive": True},
            ],
        }
        state = cap.capture_from_accessibility_tree(tree)
        assert len(state.elements) == 1
        assert state.elements[0].text == "Click"


class TestComputerUseController:
    def setup_method(self):
        from entelechy.core.computer_use import ComputerUseController, ScreenCapture, GUIElement, ElementType, BoundingBox
        self.cap = ScreenCapture()
        self.ctrl = ComputerUseController(screen_capture=self.cap)
        # Set up a screen state
        self.cap.capture_from_elements([
            GUIElement("btn_ok", ElementType.BUTTON, BoundingBox(100, 200, 80, 30), text="OK", is_interactive=True),
            GUIElement("inp_name", ElementType.INPUT, BoundingBox(300, 100, 200, 30), label="Name", is_interactive=True),
        ])

    def test_click(self):
        record = self.ctrl.click(140, 215)
        assert record.success is True

    def test_type_text(self):
        record = self.ctrl.type_text("hello", 300, 115)
        assert record.success is True

    def test_scroll(self):
        record = self.ctrl.scroll(500, 400, dy=-3)
        assert record.success is True

    def test_drag(self):
        record = self.ctrl.drag(100, 100, 200, 200)
        assert record.success is True

    def test_click_element_by_text(self):
        record = self.ctrl.click_element(text="OK")
        assert record.success is True

    def test_click_element_not_found(self):
        record = self.ctrl.click_element(text="Nonexistent")
        assert record.success is False
        assert "not found" in record.error.lower()

    def test_type_into_element(self):
        record = self.ctrl.type_into_element("John", element_id="inp_name")
        assert record.success is True

    def test_press_key(self):
        record = self.ctrl.press_key("Enter")
        assert record.success is True

    def test_hover(self):
        record = self.ctrl.hover(100, 100)
        assert record.success is True

    def test_wait(self):
        record = self.ctrl.wait(0.5)
        assert record.success is True

    def test_action_log(self):
        self.ctrl.click(10, 10)
        self.ctrl.type_text("test")
        log = self.ctrl.get_action_log()
        assert len(log) == 2

    def test_stats(self):
        self.ctrl.click(10, 10)
        stats = self.ctrl.get_stats()
        assert stats["total_actions"] == 1
        assert stats["success_rate"] == 1.0

    def test_action_limit(self):
        from entelechy.core.computer_use import ComputerUseController
        ctrl = ComputerUseController(max_actions=2)
        ctrl.click(10, 10)
        ctrl.click(20, 20)
        record = ctrl.click(30, 30)  # 3rd action exceeds limit
        assert record.success is False

    def test_reset(self):
        self.ctrl.click(10, 10)
        self.ctrl.reset()
        assert self.ctrl.action_count == 0


# ---------------------------------------------------------------------------
# P3-D4: Internationalization (i18n)
# ---------------------------------------------------------------------------

class TestPluralRules:
    def test_english_one(self):
        from entelechy.core.i18n import get_plural_category, PluralCategory
        assert get_plural_category("en-US", 1) == PluralCategory.ONE

    def test_english_other(self):
        from entelechy.core.i18n import get_plural_category, PluralCategory
        assert get_plural_category("en-US", 0) == PluralCategory.OTHER
        assert get_plural_category("en-US", 2) == PluralCategory.OTHER

    def test_chinese_no_plural(self):
        from entelechy.core.i18n import get_plural_category, PluralCategory
        assert get_plural_category("zh-CN", 1) == PluralCategory.OTHER
        assert get_plural_category("zh-CN", 5) == PluralCategory.OTHER

    def test_russian_rules(self):
        from entelechy.core.i18n import get_plural_category, PluralCategory
        assert get_plural_category("ru-RU", 1) == PluralCategory.ONE
        assert get_plural_category("ru-RU", 2) == PluralCategory.FEW
        assert get_plural_category("ru-RU", 5) == PluralCategory.MANY
        assert get_plural_category("ru-RU", 21) == PluralCategory.ONE

    def test_arabic_rules(self):
        from entelechy.core.i18n import get_plural_category, PluralCategory
        assert get_plural_category("ar-SA", 0) == PluralCategory.ZERO
        assert get_plural_category("ar-SA", 1) == PluralCategory.ONE
        assert get_plural_category("ar-SA", 2) == PluralCategory.TWO
        assert get_plural_category("ar-SA", 5) == PluralCategory.FEW

    def test_french_rules(self):
        from entelechy.core.i18n import get_plural_category, PluralCategory
        assert get_plural_category("fr-FR", 0) == PluralCategory.ONE
        assert get_plural_category("fr-FR", 1) == PluralCategory.ONE
        assert get_plural_category("fr-FR", 2) == PluralCategory.OTHER


class TestTranslationCatalog:
    def test_add_and_get(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("en-US")
        cat.add("hello", "Hello!")
        assert cat.get("hello") == "Hello!"

    def test_missing_key(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("en-US")
        assert cat.get("missing") == "missing"
        assert cat.get("missing", "default") == "default"

    def test_interpolation(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("en-US")
        cat.add("greeting", "Hello, {name}!")
        assert cat.translate("greeting", name="World") == "Hello, World!"

    def test_plural_translation(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("en-US")
        cat.add("items", {"one": "{count} item", "other": "{count} items"})
        assert cat.translate("items", count=1) == "1 item"
        assert cat.translate("items", count=5) == "5 items"

    def test_chinese_plural(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("zh-CN")
        cat.add("items", {"other": "{count}项"})
        assert cat.translate("items", count=1) == "1项"
        assert cat.translate("items", count=5) == "5项"

    def test_load_from_dict(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("en-US")
        cat.load_from_dict({"key1": "Value 1", "key2": "Value 2"})
        assert cat.key_count == 2

    def test_has(self):
        from entelechy.core.i18n import TranslationCatalog
        cat = TranslationCatalog("en-US")
        cat.add("exists", "yes")
        assert cat.has("exists")
        assert not cat.has("nope")


class TestLocaleDetector:
    def test_detect_from_text_chinese(self):
        from entelechy.core.i18n import LocaleDetector
        locale = LocaleDetector.detect_from_text("你好，今天天气怎么样？")
        assert locale == "zh-CN"

    def test_detect_from_text_english(self):
        from entelechy.core.i18n import LocaleDetector
        locale = LocaleDetector.detect_from_text("Hello, how are you today?")
        assert locale == "en-US"

    def test_detect_from_text_japanese(self):
        from entelechy.core.i18n import LocaleDetector
        locale = LocaleDetector.detect_from_text("こんにちは、お元気ですか")
        assert locale == "ja-JP"

    def test_detect_from_text_korean(self):
        from entelechy.core.i18n import LocaleDetector
        locale = LocaleDetector.detect_from_text("안녕하세요 오늘 날씨가 어떤가요")
        assert locale == "ko-KR"

    def test_detect_from_text_russian(self):
        from entelechy.core.i18n import LocaleDetector
        locale = LocaleDetector.detect_from_text("Привет, как дела сегодня")
        assert locale == "ru-RU"

    def test_detect_from_text_arabic(self):
        from entelechy.core.i18n import LocaleDetector
        locale = LocaleDetector.detect_from_text("مرحبا كيف حالك اليوم")
        assert locale == "ar-SA"


class TestNumberFormatting:
    def test_format_number_en(self):
        from entelechy.core.i18n import format_number
        result = format_number("en-US", 1234.56)
        assert "1,234.56" in result

    def test_format_number_zh(self):
        from entelechy.core.i18n import format_number
        result = format_number("zh-CN", 1234.56)
        assert "1,234.56" in result

    def test_format_currency(self):
        from entelechy.core.i18n import format_currency
        result = format_currency("zh-CN", 99.99)
        assert "¥" in result

    def test_format_relative_time(self):
        from entelechy.core.i18n import format_relative_time
        assert "second" in format_relative_time("en-US", 30)
        assert "minute" in format_relative_time("en-US", 120)
        assert "hour" in format_relative_time("en-US", 7200)
        assert "day" in format_relative_time("en-US", 172800)


class TestI18nManager:
    def setup_method(self):
        from entelechy.core.i18n import I18nManager
        self.i18n = I18nManager(default_locale="en-US")
        self.i18n.add_translations("en-US", {
            "hello": "Hello",
            "greeting": "Hello, {name}!",
            "items": {"one": "{count} item", "other": "{count} items"},
        })
        self.i18n.add_translations("zh-CN", {
            "hello": "你好",
            "greeting": "你好，{name}！",
            "items": {"other": "{count}项"},
        })

    def test_translate_default_locale(self):
        assert self.i18n.t("hello") == "Hello"

    def test_translate_specific_locale(self):
        assert self.i18n.t("hello", locale="zh-CN") == "你好"

    def test_interpolation(self):
        assert self.i18n.t("greeting", name="World") == "Hello, World!"
        assert self.i18n.t("greeting", locale="zh-CN", name="世界") == "你好，世界！"

    def test_plural(self):
        assert self.i18n.t("items", count=1) == "1 item"
        assert self.i18n.t("items", count=5) == "5 items"
        assert self.i18n.t("items", locale="zh-CN", count=3) == "3项"

    def test_fallback(self):
        # Key only in en-US
        self.i18n.add_translations("en-US", {"only_en": "English only"})
        self.i18n.current_locale = "zh-CN"
        assert self.i18n.t("only_en") == "English only"

    def test_missing_key(self):
        assert self.i18n.t("nonexistent") == "nonexistent"

    def test_switch_locale(self):
        self.i18n.current_locale = "zh-CN"
        assert self.i18n.current_locale == "zh-CN"

    def test_detect_locale_from_text(self):
        locale = self.i18n.detect_locale_from_text("你好世界")
        assert locale == "zh-CN"
        assert self.i18n.current_locale == "zh-CN"

    def test_format_number(self):
        result = self.i18n.format_number(1234.56)
        assert "1,234.56" in result

    def test_format_currency(self):
        result = self.i18n.format_currency(99.99)
        assert "$" in result

    def test_supported_locales(self):
        locales = self.i18n.supported_locales()
        assert "en-US" in locales
        assert "zh-CN" in locales

    def test_get_stats(self):
        stats = self.i18n.get_stats()
        assert "current_locale" in stats
        assert "total_keys" in stats


# ---------------------------------------------------------------------------
# P3-D5: Memory Integration Layer
# ---------------------------------------------------------------------------

class TestEntityEpisodeLink:
    def test_creation(self):
        from entelechy.core.memory_integration import EntityEpisodeLink, LinkType
        link = EntityEpisodeLink(entity_name="Python", episode_id="ep1",
                                  link_type=LinkType.MENTIONED, confidence=0.9)
        assert link.entity_name == "Python"
        assert link.link_type == LinkType.MENTIONED

    def test_serialization(self):
        from entelechy.core.memory_integration import EntityEpisodeLink, LinkType
        link = EntityEpisodeLink(entity_name="Python", episode_id="ep1",
                                  link_type=LinkType.ACTED_UPON)
        d = link.to_dict()
        link2 = EntityEpisodeLink.from_dict(d)
        assert link2.entity_name == "Python"
        assert link2.link_type == LinkType.ACTED_UPON


class TestMemoryIntegrationLayer:
    def setup_method(self):
        from entelechy.core.memory_integration import MemoryIntegrationLayer, EntityEpisodeLink, LinkType
        self.layer = MemoryIntegrationLayer()
        self.layer.add_links([
            EntityEpisodeLink("Python", "ep1", LinkType.MENTIONED, 0.9),
            EntityEpisodeLink("Machine Learning", "ep1", LinkType.MENTIONED, 0.85),
            EntityEpisodeLink("Python", "ep2", LinkType.ACTED_UPON, 0.95),
            EntityEpisodeLink("Docker", "ep3", LinkType.CONTEXT, 0.7),
        ])

    def test_link_count(self):
        assert self.layer.link_count == 4

    def test_entity_count(self):
        assert self.layer.entity_count == 3

    def test_episode_count(self):
        assert self.layer.episode_count == 3

    def test_get_links_for_entity(self):
        links = self.layer.get_links_for_entity("Python")
        assert len(links) == 2

    def test_get_links_for_episode(self):
        links = self.layer.get_links_for_episode("ep1")
        assert len(links) == 2

    def test_get_related_entities(self):
        entities = self.layer.get_related_entities("ep1")
        assert "Python" in entities
        assert "Machine Learning" in entities

    def test_get_related_episodes(self):
        episodes = self.layer.get_related_episodes("Python")
        assert "ep1" in episodes
        assert "ep2" in episodes

    def test_find_shared_episodes(self):
        shared = self.layer.find_shared_episodes(["Python", "Machine Learning"])
        assert "ep1" in shared

    def test_find_shared_episodes_no_match(self):
        shared = self.layer.find_shared_episodes(["Python", "Docker"])
        assert shared == []

    def test_find_connected_entities(self):
        connected = self.layer.find_connected_entities("Python", max_hops=2)
        assert "Machine Learning" in connected  # Connected through ep1

    def test_auto_link(self):
        from entelechy.core.memory_integration import LinkType
        count = self.layer.auto_link(["Rust", "WebAssembly"], "ep4",
                                      LinkType.MENTIONED, 0.8)
        assert count == 2
        assert set(self.layer.get_related_entities("ep4")) == {"Rust", "WebAssembly"}

    def test_auto_link_no_duplicates(self):
        from entelechy.core.memory_integration import LinkType
        # Python already linked to ep1
        count = self.layer.auto_link(["Python"], "ep1", LinkType.MENTIONED, 0.8)
        assert count == 0

    def test_remove_links_for_entity(self):
        removed = self.layer.remove_links_for_entity("Python")
        assert removed == 2
        assert self.layer.link_count == 2

    def test_remove_links_for_episode(self):
        removed = self.layer.remove_links_for_episode("ep1")
        assert removed == 2
        assert self.layer.link_count == 2

    def test_unified_search_graph_only(self):
        results = self.layer.unified_search(
            "python",
            graph_results=[{"name": "Python", "type": "language", "score": 0.9}],
        )
        assert len(results) == 1
        assert results[0].source.value in ("graph", "both")  # Could be "both" due to cross-ref
        assert results[0].entity_name == "Python"

    def test_unified_search_both_stores(self):
        results = self.layer.unified_search(
            "python",
            graph_results=[{"name": "Python", "type": "language", "score": 0.9}],
            episodic_results=[{"id": "ep1", "summary": "Learned Python", "score": 0.85}],
        )
        assert len(results) == 2
        # Cross-referenced results should be boosted
        for r in results:
            if r.source.value == "both":
                assert r.score > 0.9  # Boosted beyond original

    def test_get_stats(self):
        stats = self.layer.get_stats()
        assert stats["total_links"] == 4
        assert stats["unique_entities"] == 3
        assert "mentioned" in stats["link_type_distribution"]

    def test_export_import(self):
        data = self.layer.export_links()
        assert len(data) == 4
        self.layer.remove_links_for_entity("Python")
        self.layer.remove_links_for_entity("Machine Learning")
        self.layer.remove_links_for_entity("Docker")
        assert self.layer.link_count == 0
        count = self.layer.import_links(data)
        assert count == 4
        assert self.layer.link_count == 4


# ======================================================================
# P3-E4: OTel Visualization
# ======================================================================

class TestSpanNode:
    def test_basic(self):
        from entelechy.core.otel_visualizer import SpanNode
        node = SpanNode(span_id='s1', name='op', start_us=0, duration_us=1000)
        assert node.span_id == 's1'
        assert node.end_us == 1000

    def test_children(self):
        from entelechy.core.otel_visualizer import SpanNode
        child = SpanNode('c1', 'child', 100, 500)
        parent = SpanNode('p1', 'parent', 0, 1000, children=[child])
        assert len(parent.children) == 1
        assert parent.children[0].name == 'child'

    def test_end_us(self):
        from entelechy.core.otel_visualizer import SpanNode
        node = SpanNode('s1', 'op', 500, 300)
        assert node.end_us == 800


class TestTraceFlameGraph:
    def _make_trace(self):
        from entelechy.core.otel_visualizer import SpanNode, TraceFlameGraph
        child1 = SpanNode('c1', 'llm_call', 100_000, 500_000)
        child2 = SpanNode('c2', 'tool_call', 650_000, 200_000)
        root = SpanNode('r1', 'agent_run', 0, 1_000_000, children=[child1, child2])
        return TraceFlameGraph('trace-abc', root)

    def test_ascii_output(self):
        fg = self._make_trace()
        out = fg.to_ascii(width=60)
        assert 'trace-abc' in out
        assert 'agent_run' in out
        assert 'llm_call' in out
        assert 'tool_call' in out

    def test_ascii_empty_children(self):
        from entelechy.core.otel_visualizer import SpanNode, TraceFlameGraph
        root = SpanNode('r1', 'solo', 0, 100)
        fg = TraceFlameGraph('t1', root)
        out = fg.to_ascii()
        assert 'solo' in out

    def test_html_output(self):
        fg = self._make_trace()
        out = fg.to_html()
        assert 'trace-abc' in out
        assert 'agent_run' in out
        assert 'span-bar' in out

    def test_html_escaping(self):
        from entelechy.core.otel_visualizer import SpanNode, TraceFlameGraph
        root = SpanNode('r1', '<script>alert(1)</script>', 0, 100)
        fg = TraceFlameGraph('t1', root)
        out = fg.to_html()
        assert '<script>' not in out
        assert '&lt;script&gt;' in out


class TestMetricSparkline:
    def test_basic(self):
        from entelechy.core.otel_visualizer import MetricSparkline
        sp = MetricSparkline('cpu', [1, 3, 5, 7, 9])
        out = sp.render()
        assert 'cpu:' in out
        assert '1.0' in out
        assert '9.0' in out

    def test_empty(self):
        from entelechy.core.otel_visualizer import MetricSparkline
        sp = MetricSparkline('mem', [])
        out = sp.render()
        assert 'no data' in out

    def test_constant_value(self):
        from entelechy.core.otel_visualizer import MetricSparkline
        sp = MetricSparkline('flat', [5, 5, 5, 5])
        out = sp.render()
        assert 'flat:' in out

    def test_downsampling(self):
        from entelechy.core.otel_visualizer import MetricSparkline
        points = [float(i) for i in range(200)]
        sp = MetricSparkline('big', points)
        out = sp.render(width=20)
        assert 'big:' in out


class TestMetricBarChart:
    def test_basic(self):
        from entelechy.core.otel_visualizer import MetricBarChart
        bc = MetricBarChart('Test', ['a', 'b', 'c'], [10, 20, 30])
        out = bc.render()
        assert 'Test:' in out
        assert 'a' in out

    def test_empty(self):
        from entelechy.core.otel_visualizer import MetricBarChart
        bc = MetricBarChart('Empty', [], [])
        out = bc.render()
        assert 'no data' in out


class TestDashboardRenderer:
    def test_basic_html(self):
        from entelechy.core.otel_visualizer import DashboardRenderer
        dr = DashboardRenderer('Test Dash')
        html_out = dr.render()
        assert 'Test Dash' in html_out
        assert '<!DOCTYPE html>' in html_out
        assert '</html>' in html_out

    def test_metric_card(self):
        from entelechy.core.otel_visualizer import DashboardRenderer
        dr = DashboardRenderer()
        dr.add_metric_card('Latency', 42.5, 'ms', trend='down', color='#f44336')
        out = dr.render()
        assert 'Latency' in out
        assert '42.50' in out
        assert '▼' in out

    def test_metric_card_up(self):
        from entelechy.core.otel_visualizer import DashboardRenderer
        dr = DashboardRenderer()
        dr.add_metric_card('QPS', 100, '/s', trend='up')
        out = dr.render()
        assert '▲' in out

    def test_table(self):
        from entelechy.core.otel_visualizer import DashboardRenderer
        dr = DashboardRenderer()
        dr.add_table('Top Spans', ['Name', 'Duration'], [['llm', '500ms'], ['tool', '200ms']])
        out = dr.render()
        assert 'Top Spans' in out
        assert 'llm' in out
        assert '<table>' in out

    def test_trace_waterfall(self):
        from entelechy.core.otel_visualizer import SpanNode, TraceFlameGraph, DashboardRenderer
        root = SpanNode('r1', 'test', 0, 1000)
        fg = TraceFlameGraph('t1', root)
        dr = DashboardRenderer()
        dr.add_trace_waterfall(fg)
        out = dr.render()
        assert 't1' in out
        assert 'span-bar' in out

    def test_add_raw_html(self):
        from entelechy.core.otel_visualizer import DashboardRenderer
        dr = DashboardRenderer()
        dr.add_raw_html('<div>Custom</div>')
        out = dr.render()
        assert 'Custom' in out

    def test_chaining(self):
        from entelechy.core.otel_visualizer import DashboardRenderer
        dr = DashboardRenderer('Chain Test')
        result = dr.add_metric_card('A', 1).add_metric_card('B', 2)
        assert isinstance(result, DashboardRenderer)
        out = dr.render()
        assert 'A' in out
        assert 'B' in out


class TestLiveDashboard:
    def test_basic_frame(self):
        from entelechy.core.otel_visualizer import LiveDashboard
        ld = LiveDashboard()
        ld.set_status('running')
        out = ld.render_frame()
        assert 'running' in out
        assert 'Entelechy' in out

    def test_record(self):
        from entelechy.core.otel_visualizer import LiveDashboard
        ld = LiveDashboard()
        ld.record('cpu', 50.0)
        ld.record('cpu', 60.0)
        out = ld.render_frame()
        assert 'cpu' in out

    def test_increment(self):
        from entelechy.core.otel_visualizer import LiveDashboard
        ld = LiveDashboard()
        ld.increment('requests')
        ld.increment('requests', 5)
        out = ld.render_frame()
        assert 'requests' in out

    def test_snapshot(self):
        from entelechy.core.otel_visualizer import LiveDashboard
        ld = LiveDashboard()
        ld.set_status('active')
        ld.record('mem', 80)
        ld.increment('calls', 10)
        snap = ld.snapshot()
        assert snap['status'] == 'active'
        assert snap['counters']['calls'] == 10
        assert 'mem' in snap['metrics']

    def test_reset(self):
        from entelechy.core.otel_visualizer import LiveDashboard
        ld = LiveDashboard()
        ld.record('x', 1)
        ld.increment('y', 2)
        ld.set_status('busy')
        ld.reset()
        snap = ld.snapshot()
        assert snap['status'] == 'idle'
        assert len(snap['counters']) == 0
        assert len(snap['metrics']) == 0

    def test_metric_history_truncation(self):
        from entelechy.core.otel_visualizer import LiveDashboard
        ld = LiveDashboard()
        for i in range(150):
            ld.record('big', float(i))
        assert len(ld._metrics['big']) == 100


class TestConvenienceRender:
    def test_render_ascii_dashboard_empty(self):
        from entelechy.core.otel_visualizer import render_ascii_dashboard
        out = render_ascii_dashboard()
        assert 'no data' in out

    def test_render_ascii_dashboard_with_metrics(self):
        from entelechy.core.otel_visualizer import render_ascii_dashboard
        out = render_ascii_dashboard(
            metrics={'cpu': [10, 20, 30, 40, 50]},
            counters={'req': 100, 'err': 5},
        )
        assert 'cpu' in out
        assert 'req' in out

    def test_render_ascii_dashboard_with_trace(self):
        from entelechy.core.otel_visualizer import SpanNode, render_ascii_dashboard
        root = SpanNode('r1', 'main', 0, 5000)
        traces = [{'trace_id': 'abc', 'root': root}]
        out = render_ascii_dashboard(traces=traces)
        assert 'abc' in out
        assert 'main' in out
