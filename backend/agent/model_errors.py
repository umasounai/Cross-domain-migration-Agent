"""Safe model-service errors; provider response bodies never reach storage/UI."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import re


class ModelServiceError(RuntimeError):
    def __init__(self, message, code, retry_after=None):
        super().__init__(message)
        self.user_message = message
        self.code = code
        self.retry_after = retry_after


class ModelRateLimitError(ModelServiceError):
    def __init__(self, retry_after=None, budget_exhausted=False):
        hint = f'服务建议等待约 {math.ceil(retry_after)} 秒后重试。' if retry_after else ''
        action = '本阶段调用预算已用完，进度已保存，请稍后重新执行当前步骤。' if budget_exhausted else '当前进度已保存，请稍后继续。'
        super().__init__('模型服务暂时限流（HTTP 429）。' + hint + action,
                         'model_rate_limited', retry_after)


def _seconds(value):
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError):
        return None


def rate_limit_error(error):
    """Read only small error bodies and emit allowlisted classifications."""
    headers = error.headers or {}
    delay = _seconds(headers.get('Retry-After'))
    if delay is None and headers.get('Retry-After'):
        try:
            until = parsedate_to_datetime(headers['Retry-After'])
            if until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            delay = max(0, (until - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    if delay is None:
        millis = _seconds(headers.get('retry-after-ms'))
        delay = millis / 1000 if millis is not None else None
    try:
        payload = json.loads(error.read(65536))
    except (ValueError, TypeError, OSError):
        payload = {}
    finally:
        error.close()
    body = payload.get('error', {}) if isinstance(payload, dict) else {}
    body = body if isinstance(body, dict) else {}
    terminal_codes = {'insufficient_quota', 'credit_balance_exhausted', 'organization_spend_limit_exceeded',
                      'project_spend_limit_exceeded', 'api_key_spend_limit_exceeded', 'organization_usage_limit_exceeded',
                      'billing_hard_limit_reached', 'insufficient_balance', 'quota_exhausted'}
    if any(str(body.get(field, '')).lower() in terminal_codes for field in ('code', 'type')):
        return ModelServiceError('模型服务返回额度或账户配额不足（HTTP 429）。请检查服务商配额后继续，当前进度已保存。', 'model_quota_exhausted')
    if delay is None:
        details = body.get('details', [])
        for detail in details if isinstance(details, list) else []:
            if not isinstance(detail, dict) or not str(detail.get('@type', '')).endswith('RetryInfo'):
                continue
            duration = str(detail.get('retryDelay', ''))
            if re.fullmatch(r'\d+(?:\.\d+)?s', duration):
                delay = _seconds(duration[:-1])
                break
    return ModelRateLimitError(delay)
