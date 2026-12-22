"""Honcho-style user profile modeling for personalized agent behavior.

Inspired by Honcho AI's user modeling approach, this module builds
incremental user profiles from interaction history, enabling the agent
to adapt its behavior per-user over time.

Components:
1. UserProfile: Stores preferences, behavior patterns, and interaction stats
2. UserProfileStore: Persistent storage with CRUD operations
3. InteractionTracker: Feeds interaction events into profile updates
4. ProfileInsights: Derives behavioral insights from raw profile data

Usage:
    from entelechy.memory.user_profile import UserProfileStore, InteractionTracker

    store = UserProfileStore()
    tracker = InteractionTracker(store)

    await tracker.track("user_123", "message_sent", {"platform": "feishu"})
    profile = store.get_profile("user_123")
    insights = profile.get_insights()
"""
from __future__ import annotations

import json
import logging
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

class InteractionType(str, Enum):
    """Types of user interactions."""
    MESSAGE_SENT = "message_sent"
    MESSAGE_RECEIVED = "message_received"
    TOOL_USED = "tool_used"
    SKILL_INVOKED = "skill_invoked"
    PREFERENCE_EXPRESSED = "preference_expressed"
    FEEDBACK_GIVEN = "feedback_given"
    ERROR_ENCOUNTERED = "error_encountered"
    SESSION_STARTED = "session_started"
    SESSION_ENDED = "session_ended"


class ExpertiseLevel(str, Enum):
    """User expertise level based on interaction patterns."""
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"


@dataclass
class InteractionEvent:
    """A single interaction event."""
    event_type: InteractionType
    timestamp: float = field(default_factory=time.time)
    data: dict[str, Any] = field(default_factory=dict)
    session_id: str = ""


@dataclass
class Preference:
    """A user preference with confidence score."""
    key: str
    value: Any
    confidence: float = 1.0  # 0.0 - 1.0
    source: str = "explicit"  # explicit | inferred | default
    updated_at: float = field(default_factory=time.time)
    times_reinforced: int = 1

    def reinforce(self) -> None:
        """Reinforce this preference, increasing confidence."""
        self.times_reinforced += 1
        self.confidence = min(1.0, self.confidence + 0.1)
        self.updated_at = time.time()

    def decay(self, factor: float = 0.95) -> None:
        """Decay confidence over time."""
        self.confidence *= factor
        self.updated_at = time.time()


@dataclass
class BehaviorPattern:
    """A detected behavior pattern."""
    pattern_type: str  # e.g., "peak_hours", "preferred_tools", "topic_affinity"
    description: str
    data: dict[str, Any]
    confidence: float = 0.5
    detected_at: float = field(default_factory=time.time)
    occurrence_count: int = 1


@dataclass
class UserProfile:
    """Comprehensive user profile built from interaction history.

    Attributes:
        user_id: Unique user identifier.
        preferences: Explicit and inferred preferences.
        interaction_counts: Counts by interaction type.
        topic_affinity: Topic → frequency mapping.
        tool_usage: Tool name → usage count.
        peak_hours: Hours of day when user is most active.
        behavior_patterns: Detected behavior patterns.
        expertise_scores: Skill area → proficiency mapping.
        session_count: Total sessions.
        first_seen: Timestamp of first interaction.
        last_seen: Timestamp of most recent interaction.
        metadata: Arbitrary metadata.
    """
    user_id: str
    preferences: dict[str, Preference] = field(default_factory=dict)
    interaction_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    topic_affinity: dict[str, float] = field(default_factory=dict)
    tool_usage: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    peak_hours: dict[int, int] = field(default_factory=lambda: defaultdict(int))  # hour → count
    behavior_patterns: list[BehaviorPattern] = field(default_factory=list)
    expertise_scores: dict[str, float] = field(default_factory=dict)
    session_count: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # Preference management
    # ------------------------------------------------------------------

    def set_preference(self, key: str, value: Any, source: str = "explicit",
                       confidence: float = 1.0) -> None:
        """Set or update a preference."""
        if key in self.preferences:
            self.preferences[key].value = value
            self.preferences[key].source = source
            if source == "explicit":
                self.preferences[key].reinforce()
            self.preferences[key].updated_at = time.time()
        else:
            self.preferences[key] = Preference(
                key=key, value=value, confidence=confidence, source=source,
            )

    def get_preference(self, key: str, default: Any = None) -> Any:
        """Get a preference value."""
        pref = self.preferences.get(key)
        return pref.value if pref else default

    def remove_preference(self, key: str) -> bool:
        """Remove a preference. Returns True if found."""
        if key in self.preferences:
            del self.preferences[key]
            return True
        return False

    # ------------------------------------------------------------------
    # Interaction tracking
    # ------------------------------------------------------------------

    def record_interaction(self, event: InteractionEvent) -> None:
        """Record an interaction event, updating profile."""
        now = event.timestamp

        if self.first_seen == 0.0:
            self.first_seen = now
        self.last_seen = now

        # Update interaction counts
        self.interaction_counts[event.event_type.value] += 1

        # Track peak hours
        hour = int(time.localtime(now).tm_hour)
        self.peak_hours[hour] += 1

        # Track tool usage
        if event.event_type == InteractionType.TOOL_USED:
            tool = event.data.get("tool", "unknown")
            self.tool_usage[tool] += 1

        # Track topic affinity
        if "topic" in event.data:
            topic = event.data["topic"]
            self.topic_affinity[topic] = self.topic_affinity.get(topic, 0) + 1

        # Track skill invocation
        if event.event_type == InteractionType.SKILL_INVOKED:
            skill = event.data.get("skill", "unknown")
            self.tool_usage[f"skill:{skill}"] += 1

        # Track session
        if event.event_type == InteractionType.SESSION_STARTED:
            self.session_count += 1

        # Track feedback for preference inference
        if event.event_type == InteractionType.FEEDBACK_GIVEN:
            self._process_feedback(event.data)

    def _process_feedback(self, data: dict[str, Any]) -> None:
        """Process user feedback to infer preferences."""
        feedback_type = data.get("type", "")
        if feedback_type == "positive":
            # Reinforce related preference
            topic = data.get("topic", "")
            if topic:
                self.topic_affinity[topic] = self.topic_affinity.get(topic, 0) + 2
        elif feedback_type == "negative":
            topic = data.get("topic", "")
            if topic and topic in self.topic_affinity:
                self.topic_affinity[topic] = max(0, self.topic_affinity[topic] - 1)

    # ------------------------------------------------------------------
    # Insights
    # ------------------------------------------------------------------

    def get_insights(self) -> dict[str, Any]:
        """Derive behavioral insights from the profile."""
        return {
            "expertise_level": self._infer_expertise(),
            "primary_topics": self._top_topics(5),
            "preferred_tools": self._top_tools(5),
            "active_hours": self._active_hours(),
            "interaction_style": self._infer_interaction_style(),
            "total_interactions": sum(self.interaction_counts.values()),
            "engagement_score": self._engagement_score(),
            "preference_count": len(self.preferences),
            "behavior_patterns": len(self.behavior_patterns),
        }

    def _infer_expertise(self) -> ExpertiseLevel:
        """Infer expertise level from interaction patterns."""
        total = sum(self.interaction_counts.values())
        tool_variety = len([k for k in self.tool_usage if not k.startswith("skill:")])
        skill_variety = len([k for k in self.tool_usage if k.startswith("skill:")])

        # Simple heuristic
        if total > 200 and tool_variety > 5 and skill_variety > 3:
            return ExpertiseLevel.EXPERT
        elif total > 50 and tool_variety > 3:
            return ExpertiseLevel.ADVANCED
        elif total > 10:
            return ExpertiseLevel.INTERMEDIATE
        return ExpertiseLevel.BEGINNER

    def _top_topics(self, n: int) -> list[tuple[str, float]]:
        """Get top-N topics by affinity score."""
        sorted_topics = sorted(self.topic_affinity.items(), key=lambda x: x[1], reverse=True)
        return sorted_topics[:n]

    def _top_tools(self, n: int) -> list[tuple[str, int]]:
        """Get top-N tools by usage count."""
        sorted_tools = sorted(self.tool_usage.items(), key=lambda x: x[1], reverse=True)
        return sorted_tools[:n]

    def _active_hours(self) -> list[int]:
        """Get the user's most active hours (top 3)."""
        if not self.peak_hours:
            return []
        sorted_hours = sorted(self.peak_hours.items(), key=lambda x: x[1], reverse=True)
        return [h for h, _ in sorted_hours[:3]]

    def _infer_interaction_style(self) -> str:
        """Infer interaction style from patterns."""
        msg_count = self.interaction_counts.get("message_sent", 0)
        tool_count = sum(v for k, v in self.tool_usage.items() if not k.startswith("skill:"))

        if tool_count > msg_count * 2:
            return "tool_heavy"
        elif msg_count > tool_count * 2:
            return "conversational"
        else:
            return "balanced"

    def _engagement_score(self) -> float:
        """Compute engagement score (0.0 - 1.0).

        Based on: interaction frequency, session count, preference count.
        """
        total_interactions = sum(self.interaction_counts.values())
        if total_interactions == 0:
            return 0.0

        # Interaction frequency component
        freq_score = min(1.0, math.log1p(total_interactions) / math.log1p(500))

        # Session depth component
        avg_session = total_interactions / max(1, self.session_count)
        depth_score = min(1.0, avg_session / 20)

        # Preference richness component
        pref_score = min(1.0, len(self.preferences) / 10)

        return round(freq_score * 0.4 + depth_score * 0.35 + pref_score * 0.25, 3)

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Serialize profile to dict."""
        return {
            "user_id": self.user_id,
            "preferences": {k: {"value": v.value, "confidence": v.confidence,
                                "source": v.source, "times_reinforced": v.times_reinforced}
                           for k, v in self.preferences.items()},
            "interaction_counts": dict(self.interaction_counts),
            "topic_affinity": self.topic_affinity,
            "tool_usage": dict(self.tool_usage),
            "peak_hours": dict(self.peak_hours),
            "behavior_patterns": [
                {"type": p.pattern_type, "description": p.description,
                 "data": p.data, "confidence": p.confidence}
                for p in self.behavior_patterns
            ],
            "expertise_scores": self.expertise_scores,
            "session_count": self.session_count,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "metadata": self.metadata,
        }


# ---------------------------------------------------------------------------
# UserProfileStore
# ---------------------------------------------------------------------------

class UserProfileStore:
    """Persistent storage for user profiles.

    Supports:
    - In-memory + JSONL persistence
    - CRUD operations
    - Batch profile queries
    - Auto-save on modification
    """

    def __init__(self, persist_path: str = "") -> None:
        self._profiles: dict[str, UserProfile] = {}
        self._persist_path = persist_path
        self._modified = False

        if persist_path:
            self._load()

    def get_profile(self, user_id: str) -> UserProfile:
        """Get or create a profile for a user."""
        if user_id not in self._profiles:
            self._profiles[user_id] = UserProfile(user_id=user_id)
            self._modified = True
        return self._profiles[user_id]

    def get_or_none(self, user_id: str) -> UserProfile | None:
        """Get profile if exists, else None."""
        return self._profiles.get(user_id)

    def update_profile(self, profile: UserProfile) -> None:
        """Update an existing profile."""
        self._profiles[profile.user_id] = profile
        self._modified = True

    def delete_profile(self, user_id: str) -> bool:
        """Delete a profile. Returns True if found."""
        if user_id in self._profiles:
            del self._profiles[user_id]
            self._modified = True
            return True
        return False

    def list_user_ids(self) -> list[str]:
        """List all known user IDs."""
        return list(self._profiles.keys())

    def list_profiles(self) -> list[UserProfile]:
        """List all profiles."""
        return list(self._profiles.values())

    def get_profiles_by_topic(self, topic: str, min_affinity: float = 1.0) -> list[UserProfile]:
        """Find profiles with affinity for a topic."""
        return [
            p for p in self._profiles.values()
            if p.topic_affinity.get(topic, 0) >= min_affinity
        ]

    @property
    def profile_count(self) -> int:
        return len(self._profiles)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self) -> bool:
        """Save all profiles to disk."""
        if not self._persist_path:
            return False
        try:
            path = Path(self._persist_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                for profile in self._profiles.values():
                    f.write(json.dumps(profile.to_dict(), ensure_ascii=False) + "\n")
            self._modified = False
            return True
        except OSError as exc:
            logger.warning("Failed to save profiles: %s", exc)
            return False

    def _load(self) -> None:
        """Load profiles from disk."""
        path = Path(self._persist_path)
        if not path.exists():
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    profile = self._from_dict(data)
                    self._profiles[profile.user_id] = profile
            logger.info("Loaded %d user profiles from %s", len(self._profiles), path)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load profiles: %s", exc)

    @staticmethod
    def _from_dict(data: dict[str, Any]) -> UserProfile:
        """Reconstruct a UserProfile from serialized dict."""
        profile = UserProfile(
            user_id=data["user_id"],
            interaction_counts=defaultdict(int, data.get("interaction_counts", {})),
            topic_affinity=data.get("topic_affinity", {}),
            tool_usage=defaultdict(int, data.get("tool_usage", {})),
            peak_hours=defaultdict(int, data.get("peak_hours", {})),
            expertise_scores=data.get("expertise_scores", {}),
            session_count=data.get("session_count", 0),
            first_seen=data.get("first_seen", 0.0),
            last_seen=data.get("last_seen", 0.0),
            metadata=data.get("metadata", {}),
        )

        # Reconstruct preferences
        for k, v in data.get("preferences", {}).items():
            profile.preferences[k] = Preference(
                key=k, value=v["value"], confidence=v.get("confidence", 1.0),
                source=v.get("source", "explicit"),
                times_reinforced=v.get("times_reinforced", 1),
            )

        # Reconstruct behavior patterns
        for p in data.get("behavior_patterns", []):
            profile.behavior_patterns.append(BehaviorPattern(
                pattern_type=p["type"],
                description=p["description"],
                data=p.get("data", {}),
                confidence=p.get("confidence", 0.5),
            ))

        return profile


# ---------------------------------------------------------------------------
# InteractionTracker
# ---------------------------------------------------------------------------

class InteractionTracker:
    """Tracks user interactions and feeds them into profiles.

    Usage:
        store = UserProfileStore()
        tracker = InteractionTracker(store)

        tracker.track("user_123", InteractionType.MESSAGE_SENT,
                       data={"platform": "feishu"})
    """

    def __init__(self, store: UserProfileStore) -> None:
        self._store = store

    def track(
        self,
        user_id: str,
        event_type: InteractionType,
        data: dict[str, Any] | None = None,
        session_id: str = "",
    ) -> None:
        """Record an interaction event for a user."""
        profile = self._store.get_profile(user_id)
        event = InteractionEvent(
            event_type=event_type,
            data=data or {},
            session_id=session_id,
        )
        profile.record_interaction(event)

    def track_preference(self, user_id: str, key: str, value: Any,
                         source: str = "explicit") -> None:
        """Track an explicit or inferred preference."""
        profile = self._store.get_profile(user_id)
        profile.set_preference(key, value, source=source)

    def track_feedback(self, user_id: str, feedback_type: str,
                       topic: str = "", data: dict[str, Any] | None = None) -> None:
        """Track user feedback."""
        profile = self._store.get_profile(user_id)
        event = InteractionEvent(
            event_type=InteractionType.FEEDBACK_GIVEN,
            data={"type": feedback_type, "topic": topic, **(data or {})},
        )
        profile.record_interaction(event)

    def get_insights(self, user_id: str) -> dict[str, Any]:
        """Get behavioral insights for a user."""
        profile = self._store.get_profile(user_id)
        return profile.get_insights()

    def batch_track(self, interactions: list[tuple[str, InteractionType, dict]]) -> int:
        """Batch-track multiple interactions.

        Args:
            interactions: List of (user_id, event_type, data) tuples.

        Returns:
            Number of interactions tracked.
        """
        count = 0
        for user_id, event_type, data in interactions:
            self.track(user_id, event_type, data)
            count += 1
        return count
