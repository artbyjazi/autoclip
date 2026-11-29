"""Terminal job state must survive a subscriber backlog."""

from autoclip.jobs.events import QUEUE_SIZE, Event, EventBroker


async def test_terminal_event_survives_full_queue_and_later_progress():
    broker = EventBroker()
    async with broker.listen("job") as queue:
        for _ in range(QUEUE_SIZE):
            broker._publish_on_loop(Event(type="progress", job_id="job"))
        broker._publish_on_loop(Event(type="done", job_id="job"))
        broker._publish_on_loop(Event(type="progress", job_id="job"))
        events = [await queue.get() for _ in range(queue.qsize())]
        assert events[-1].type == "done"
        assert len(events) == QUEUE_SIZE
    assert broker.subscriber_count("job") == 0
    assert not broker._terminal_queues


async def test_subscription_is_live_before_snapshot_read():
    broker = EventBroker()
    async with broker.listen("job") as queue:
        assert broker.subscriber_count("job") == 1
        # Completion between registration and a snapshot is retained.
        broker._publish_on_loop(Event(type="done", job_id="job"))
        assert (await queue.get()).type == "done"
