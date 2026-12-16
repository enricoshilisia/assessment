"""Long tasks must not hold the request open when there is no broker."""

import threading

from apps.core.dispatch import dispatch


class _Task:
    name = "test.task"

    def __init__(self):
        self.ran = threading.Event()
        self.thread = None
        self.delayed = None

    def apply(self, args=(), kwargs=None):
        self.thread = threading.current_thread()
        self.ran.set()

    def delay(self, *args, **kwargs):
        self.delayed = args


def test_without_a_broker_the_task_runs_off_the_request_thread(settings):
    settings.TASKS_IN_BACKGROUND_THREAD = True
    task = _Task()
    dispatch(task, 42)
    assert task.ran.wait(5)
    assert task.thread is not threading.current_thread()
    assert task.delayed is None


def test_with_a_broker_it_is_plain_celery(settings):
    settings.TASKS_IN_BACKGROUND_THREAD = False
    task = _Task()
    dispatch(task, 42)
    assert task.delayed == (42,)
    assert not task.ran.is_set()
