"""Custom exceptions. Messages are written for a shop worker, not a programmer."""


class InvoiceExtractorError(Exception):
    """Base class for every error this app raises on purpose."""


class NoTextError(InvoiceExtractorError):
    """The PDF has no readable text (for example a scanned image or a broken file)."""


class LLMError(InvoiceExtractorError):
    """The DeepSeek call failed or returned something we could not use."""


class ValidationFailed(InvoiceExtractorError):
    """The invoice data failed a check, so the CSV was not written."""


class UnknownInvoiceTypeError(InvoiceExtractorError):
    """The requested invoice type is not registered."""
