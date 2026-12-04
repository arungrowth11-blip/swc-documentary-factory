"""Typed errors used by the SWC Factory orchestrator."""


class FactoryError(Exception):
    def __init__(self, stage, reason, suggestion, recoverable=False):
        self.stage = stage
        self.reason = reason
        self.suggestion = suggestion
        self.recoverable = recoverable
        super().__init__(f"[{stage}] {reason} Suggestion: {suggestion}")


class StageFailed(FactoryError):
    pass


class ValidationFailed(FactoryError):
    pass


class ConfigError(FactoryError):
    pass


class APIFailed(FactoryError):
    def __init__(self, stage, reason, suggestion, retries=0, recoverable=True):
        self.retries = retries
        super().__init__(stage, reason, suggestion, recoverable)
