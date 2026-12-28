"""Native daily history and compatibility-only downloads share the task lifecycle."""
from datetime import date
import logging
from unittest.mock import Mock

import pytest

from qmt_rpyc.adapters.bigqmt.bridge_runtime import StrategyRuntime
from qmt_rpyc.adapters.bigqmt.downloads import DownloadAdapter
from qmt_rpyc.adapters.bigqmt.transport import PipeTransport
from qmt_rpyc.adapters.errors import ProviderError
from qmt_rpyc.contracts.common import EmptyRequest
from qmt_rpyc.contracts.downloads import (
    DownloadStatus,
    FinancialDownloadRequest,
    HistoryDownloadRequest,
    TaskRequest,
)
from qmt_rpyc.server.download_service import DownloadService
from qmt_rpyc.server.downloads import DownloadTaskManager
from qmt_rpyc.transport import codec


def test_only_history_uses_the_bridge_and_all_keep_the_task_contract(caplog):
    transport = Mock()
    transport.request.return_value = True
    provider = DownloadAdapter(transport)
    manager = DownloadTaskManager(max_workers=2)
    service = DownloadService(provider, manager)
    caplog.set_level(logging.INFO, logger="qmt_rpyc.adapters.bigqmt.downloads")
    try:
        tasks = [
            service.start_history(HistoryDownloadRequest("000001.SZ", "1d", date(2026, 1, 1))),
            service.start_financials(FinancialDownloadRequest(("000001.SZ",))),
            service.start_index_weights(EmptyRequest()),
        ]
        manager._executor.shutdown(wait=True)
        assert len({task.task_id for task in tasks}) == 3
        assert [task.kind for task in tasks] == ["HISTORY", "FINANCIAL", "INDEX_WEIGHTS"]
        for task in tasks:
            result = service.get_task(TaskRequest(task.task_id))
            decoded = codec.decode(DownloadStatus, codec.encode(result))
            assert decoded.task_id == task.task_id
            assert decoded.kind == task.kind
            assert decoded.status == "completed"
            assert decoded.completed_at is not None
            assert decoded.error is decoded.progress is decoded.result is None
        transport.request.assert_called_once_with(
            'history_daily', {'code': '000001.SZ', 'start': '20260101', 'end': ''})
        assert sum("Compatibility no-op" in record.message for record in caplog.records) == 2
    finally:
        manager.shutdown()


@pytest.mark.parametrize("code", ["600000.SH", "000001.SZ", "510300.SH", "10001234.SHO",
                                  "90001234.SZO", "00700.HK", "cuL0.SF", "IO2609-C-4000.IF"])
def test_daily_command_has_one_allowlisted_native_call(code):
    native = Mock(return_value=True)
    rt = StrategyRuntime(None, {"download_history_data": native})
    assert rt.dispatch("history_daily", dict(code=code, start="20260917", end="20260918")) is True
    native.assert_called_once_with(code, "1d", "20260917", "20260918")


@pytest.mark.parametrize("patch", [
    {"code": "SH"}, {"code": "a/b.SH"}, {"code": "100000.SH,100001.SH"},
    {"code": "000001.SZ\n"}, {"period": "1m"}, {"method": "passorder"}, {"start": "20260230"},
    {"end": "20260916"}, {"start": "20260917090000"}, {"end": 20260918},
])
def test_invalid_command_never_touches_native(patch):
    native = Mock()
    rt = StrategyRuntime(None, {"download_history_data": native})
    args = dict(code="000001.SZ", start="20260917", end="20260918")
    with pytest.raises(ValueError):
        rt.dispatch("history_daily", {**args, **patch})
    native.assert_not_called()


def test_missing_function_deadline_and_wrong_thread_do_not_dispatch():
    from concurrent.futures import ThreadPoolExecutor

    args = dict(code="000001.SZ", start="", end="")
    with pytest.raises(NotImplementedError):
        StrategyRuntime(None, {}).dispatch("history_daily", args)
    native = Mock(return_value=True)
    rt = StrategyRuntime(None, {"download_history_data": native})
    with ThreadPoolExecutor(1) as worker, pytest.raises(RuntimeError):
        worker.submit(rt.dispatch, "history_daily", args).result(timeout=2)
    rt.request_deadline = 0
    with pytest.raises(ValueError, match="deadline"):
        rt.dispatch("history_daily", args)
    native.assert_not_called()


@pytest.mark.parametrize("result", [False, 1, None, "true", {"result": True}])
def test_native_acknowledgement_must_be_explicit(result):
    native = Mock(return_value=result)
    rt = StrategyRuntime(None, {"download_history_data": native})
    with pytest.raises(RuntimeError):
        rt.dispatch("history_daily", dict(code="000001.SZ", start="", end=""))
    native.assert_called_once()
    transport = Mock()
    transport.request.return_value = result
    with pytest.raises(ProviderError) as exc:
        DownloadAdapter(transport).history(HistoryDownloadRequest("000001.SZ", "1d"))
    assert exc.value.outcome == "unknown"
    transport.request.assert_called_once()


def test_lost_history_reply_is_unknown_and_never_replayed():
    exchange = Mock(side_effect=TimeoutError("lost"))
    transport = PipeTransport(exchange_fn=exchange)
    transport.instance = "1" * 32
    with pytest.raises(ProviderError) as exc:
        DownloadAdapter(transport).history(HistoryDownloadRequest("000001.SZ", "1d"))
    assert exc.value.outcome == "unknown"
    exchange.assert_called_once()


def test_invalid_history_rejected_before_task_creation():
    manager = Mock()
    service = DownloadService(DownloadAdapter(Mock()), manager)
    with pytest.raises(ProviderError) as exc:
        service.start_history(HistoryDownloadRequest("600000.SH,000001.SZ", "1d"))
    assert exc.value.category == "INVALID_ARGUMENTS"
    assert exc.value.outcome == "not_executed"
    manager.submit.assert_not_called()
