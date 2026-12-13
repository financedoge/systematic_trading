from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

DEFAULT_MAX_BYTES = 2_000_000_000  # 2 GB stream ceiling (safely below 5 GB JetStream file store)
DEFAULT_MAX_AGE_DAYS = 30


async def configure_stream(
    *,
    nats_url: str,
    stream_name: str,
    subjects: list[str],
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> dict[str, object]:
    try:
        import nats
        from nats.js.api import DiscardPolicy, StreamConfig
    except ImportError as exc:
        raise RuntimeError("NATS stream configuration requires the optional dependency: pip install -e .[queue]") from exc

    max_age_seconds = max(1, int(max_age_days)) * 86_400
    target_cfg = StreamConfig(
        name=stream_name,
        subjects=subjects,
        max_bytes=int(max_bytes),
        max_age=float(max_age_seconds),
        discard=DiscardPolicy.OLD,
    )

    connection = await nats.connect(servers=[nats_url], name="systematic-trading-stream-config")
    try:
        jetstream = connection.jetstream()
        try:
            info = await jetstream.stream_info(stream_name)
        except Exception:
            await jetstream.add_stream(config=target_cfg)
            return {
                "stream": stream_name,
                "subjects": subjects,
                "max_bytes": int(max_bytes),
                "max_age_days": int(max_age_days),
                "discard": "old",
                "action": "created",
            }
        existing_cfg = getattr(info, "config", None)
        configured_subjects = list(getattr(existing_cfg, "subjects", []) or [])
        cur_max_bytes = getattr(existing_cfg, "max_bytes", -1) or -1
        cur_max_age = getattr(existing_cfg, "max_age", 0) or 0
        cur_discard = getattr(existing_cfg, "discard", None)
        needs_update = (
            cur_max_bytes <= 0
            or cur_max_bytes > int(max_bytes)
            or cur_max_age <= 0
            or cur_discard != DiscardPolicy.OLD
        )
        if needs_update:
            update_cfg = StreamConfig(
                name=stream_name,
                subjects=configured_subjects or subjects,
                max_bytes=int(max_bytes),
                max_age=float(max_age_seconds),
                discard=DiscardPolicy.OLD,
            )
            await jetstream.update_stream(config=update_cfg)
            return {
                "stream": stream_name,
                "subjects": configured_subjects or subjects,
                "max_bytes": int(max_bytes),
                "max_age_days": int(max_age_days),
                "discard": "old",
                "action": "updated",
            }
        return {
            "stream": stream_name,
            "subjects": configured_subjects,
            "max_bytes": cur_max_bytes,
            "max_age": cur_max_age,
            "discard": str(cur_discard),
            "action": "exists",
        }
    finally:
        await connection.drain()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or verify the NATS JetStream stream for platform events.")
    parser.add_argument("--nats-url", default="nats://127.0.0.1:4222")
    parser.add_argument("--stream-name", default="ST_EVENTS")
    parser.add_argument("--subject", action="append", default=["systematic_trading.events.v1.>"])
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    args = parser.parse_args(argv)

    result = asyncio.run(
        configure_stream(
            nats_url=args.nats_url,
            stream_name=args.stream_name,
            subjects=args.subject,
            max_bytes=args.max_bytes,
            max_age_days=args.max_age_days,
        )
    )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
