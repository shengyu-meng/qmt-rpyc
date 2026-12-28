"""Daily history submission and legacy financial/index download tasks."""
import logging

from qmt_rpyc.adapters.errors import ProviderError
from qmt_rpyc.contracts.common import EmptyRequest
from qmt_rpyc.contracts.downloads import FinancialDownloadRequest, HistoryDownloadRequest

from .bridge_runtime import validate_history_code
from .conversions import sdk_range

logger = logging.getLogger(__name__)
HISTORY_DOWNLOAD_REASON = (
    "Native BigQMT daily history submission requires the matching strategy. "
    "Verify requested dates with refresh=True and fill_data=False after completion."
)
COMPATIBILITY_DOWNLOAD_REASON = (
    "Compatibility no-op: QMT manages data acquisition; "
    "task completion does not verify data readiness"
)


class DownloadAdapter:
    def __init__(self, transport):
        self.transport = transport

    def validate_history(self, request: HistoryDownloadRequest) -> None:
        try:
            validate_history_code(request.code)
        except ValueError as exc:
            raise ProviderError('INVALID_ARGUMENTS', 'downloads.start_history', str(exc)) from exc

    def history(self, request: HistoryDownloadRequest) -> None:
        start, end = sdk_range(request.start, request.end)
        accepted = self.transport.request('history_daily', dict(code=request.code, start=start, end=end))
        if accepted is not True:
            raise ProviderError('INVALID_RESULT', 'downloads.start_history',
                                'missing BigQMT acknowledgement', 'sdk_execution', 'unknown')

    def financials(self, request: FinancialDownloadRequest) -> None:
        logger.info("BigQMT FINANCIAL: %s", COMPATIBILITY_DOWNLOAD_REASON)

    def index_weights(self, request: EmptyRequest) -> None:
        logger.info("BigQMT INDEX_WEIGHTS: %s", COMPATIBILITY_DOWNLOAD_REASON)
