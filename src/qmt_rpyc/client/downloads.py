import math
import time
from datetime import date
from typing import Optional, Sequence

from qmt_rpyc.contracts.common import EmptyRequest, Failure
from qmt_rpyc.contracts.downloads import (
    DownloadStatus,
    FinancialDownloadRequest,
    HistoryDownloadRequest,
    TaskRef,
    TaskRequest,
)
from qmt_rpyc.contracts.errors import (
    DownloadFailedError,
    ProtocolError,
)
from qmt_rpyc.contracts.financials import FINANCIAL_TABLES, FinancialTable
from qmt_rpyc.contracts.market import DailyBar, Period
from qmt_rpyc.transport.codec import decode, encode

from .base import _API, _sequence


def _validate_wait(timeout, poll_interval):
    for name, number in (("timeout", timeout), ("poll_interval", poll_interval)):
        if type(number) not in (int, float) or not math.isfinite(number) or number <= 0:
            raise ValueError(name + " must be finite and positive")


class DownloadsAPI(_API):
    def start_history(self, code: str, period: Period, start: Optional[date] = None,
                       end: Optional[date] = None) -> TaskRef:
        return self._call("downloads.start_history", HistoryDownloadRequest(code, period, start, end))

    def _daily_bar(self, code: str, day: date) -> Optional[DailyBar]:
        batch = self._client.market.get_daily_bars(
            [code], start=day, end=day, adjustment="none", fill_data=False, refresh=True)
        item, = batch.items
        if isinstance(item, Failure) and item.error.error_type == "MISSING_RESULT":
            return None
        series = batch.require_all()[code]
        if not series.rows:
            return None
        if len(series.rows) != 1 or series.rows[0].trade_date != day or series.adjustment != "none":
            raise ProtocolError("unexpected instrument-day history response")
        bar = series.rows[0]
        prices = (bar.open, bar.high, bar.low, bar.close)
        if (any(v is None or not math.isfinite(v) or v <= 0 for v in prices)
                or min(prices) != bar.low or max(prices) != bar.high
                or bar.volume < 0 or not math.isfinite(bar.turnover) or bar.turnover < 0):
            raise ProtocolError("invalid daily OHLC, volume or turnover")
        return bar

    def ensure_daily_bar(self, code: str, day: date, *, timeout: float = 60,
                         poll_interval: float = 1) -> DailyBar:
        """Read one unadjusted day, submitting at most once on absence.

        Only reads are repeated. A timeout never cancels or resubmits a request.
        The caller must choose a closed session and check market-specific rules.
        """
        if type(day) is not date:
            raise ValueError("ensure_daily_bar requires a date")
        _validate_wait(timeout, poll_interval)
        deadline = time.monotonic() + timeout
        bar = self._daily_bar(code, day)
        if bar is not None:
            return bar
        if time.monotonic() >= deadline:
            raise TimeoutError("history check timed out before submission")
        ref = self.start_history(code, "1d", start=day, end=day)
        remaining = deadline - time.monotonic()
        if remaining > 0:
            try:
                self.handle(ref).require_completed(remaining, poll_interval)
            except TimeoutError as exc:
                raise TimeoutError("history task still unconfirmed: " + ref.task_id) from exc
        while time.monotonic() < deadline:
            bar = self._daily_bar(code, day)
            if bar is not None:
                return bar
            time.sleep(max(0, min(poll_interval, deadline - time.monotonic())))
        raise TimeoutError("daily data not verified for task " + ref.task_id)

    def start_financials(self, codes: Sequence[str], tables: Sequence[FinancialTable] = FINANCIAL_TABLES,
                         start: Optional[date] = None, end: Optional[date] = None) -> TaskRef:
        return self._call("downloads.start_financials", FinancialDownloadRequest(_sequence(codes), _sequence(tables), start, end))

    def start_index_weights(self) -> TaskRef:
        return self._call("downloads.start_index_weights", EmptyRequest())

    def get_task(self, task_id: str) -> DownloadStatus:
        return self._call("downloads.get_task", TaskRequest(task_id))

    def handle(self, reference: TaskRef) -> "DownloadHandle":
        return DownloadHandle(self, reference)


class DownloadHandle:
    def __init__(self, downloads: DownloadsAPI, reference: TaskRef):
        self._downloads = downloads
        self.reference = decode(TaskRef, encode(reference))

    @property
    def task_id(self):
        return self.reference.task_id

    def poll(self) -> DownloadStatus:
        status = self._downloads.get_task(self.task_id)
        if status.kind != self.reference.kind:
            raise ProtocolError("polled task kind mismatch")
        return status

    def wait(self, timeout: float = 300, poll_interval: float = 0.5) -> DownloadStatus:
        _validate_wait(timeout, poll_interval)
        deadline = time.monotonic() + timeout
        while True:
            status = self.poll()
            if status.status in ("completed", "failed"):
                return status
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("download wait timed out; task was not cancelled")
            time.sleep(min(poll_interval, remaining))

    def require_completed(self, timeout: float = 300, poll_interval: float = 0.5) -> DownloadStatus:
        status = self.wait(timeout, poll_interval)
        if status.status != "completed":
            raise DownloadFailedError(status)
        return status
