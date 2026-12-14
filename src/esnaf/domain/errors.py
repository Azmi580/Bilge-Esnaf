"""Alan hataları. Adaptörler kendi hatalarını bunlara çevirir."""

from __future__ import annotations


class EsnafError(Exception):
    """Tüm uygulama hatalarının tabanı."""


class TenantNotFound(EsnafError):
    pass


class UnknownService(EsnafError):
    pass


class SlotUnavailable(EsnafError):
    """İstenen saat dolu, kapalı ya da geçmişte."""


class InvalidSignature(EsnafError):
    """WhatsApp webhook imzası tutmadı."""


class ToolError(EsnafError):
    """Araç geçersiz argümanla çağrıldı; sonuç modele hata olarak döner."""
