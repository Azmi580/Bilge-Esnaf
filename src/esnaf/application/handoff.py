"""Devretme (handoff) akışı: kayıt aç, sohbeti işaretle, işletme sahibine haber ver."""

from __future__ import annotations

from typing import Literal

from esnaf.domain.models import (
    Conversation,
    ConversationStatus,
    Customer,
    Handoff,
    OutboundMessage,
    Tenant,
)
from esnaf.ports.repository import UnitOfWork

FALLBACK_REPLY = "Bu konuda işletme sahibimiz size dönüş yapacak."


def create_handoff(
    uow: UnitOfWork,
    tenant: Tenant,
    customer: Customer,
    conversation: Conversation,
    reason: str,
    urgency: Literal["normal", "high"] = "normal",
    channel_address: str | None = None,
) -> Handoff:
    assert conversation.id is not None
    handoff = uow.handoffs.add(
        Handoff(tenant_id=tenant.id, conversation_id=conversation.id, reason=reason, urgency=urgency)
    )
    uow.conversations.set_status(conversation.id, ConversationStatus.HANDOFF)
    if tenant.owner_wa_id:
        flag = "ACİL " if urgency == "high" else ""
        who = f"{customer.name} ({customer.wa_id})" if customer.name else customer.wa_id
        uow.outbox.enqueue(
            OutboundMessage(
                tenant_id=tenant.id,
                channel_address=channel_address,
                recipient=tenant.owner_wa_id,
                kind="owner_alert",
                body=f"{flag}Devir: {who} ile ilgilenmeniz gerekiyor. Sebep: {reason}",
            )
        )
    return handoff
