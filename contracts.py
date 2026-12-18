"""Validate the domain API boundary before passing data to the agent."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Result(BaseModel):
    model_config = ConfigDict(strict=True, extra='ignore')


class AccountResult(Result):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: int = Field(ge=0)
    storage_limit_gib: int = Field(ge=0)


class StatusResult(Result):
    service_id: str
    region: str
    status: Literal['operational', 'degraded', 'outage']
    incident_id: str | None
    description: str


class Confirmation(Result):
    ticket_id: str
    status: str


class TicketResult(Confirmation):
    user_id: str
    tenant_id: str
    service_id: str
    subject: str
    description: str
    priority: str | None = None


def validate_result(command, data, identity):
    if command.action == 'get_account':
        result = AccountResult.model_validate(data)
        if result.tenant_id != identity['tenant_id']:
            raise ValueError('account_scope')
    elif command.action == 'get_ticket':
        result = TicketResult.model_validate(data)
        if result.tenant_id != identity['tenant_id'] or result.ticket_id != command.ticket_id:
            raise ValueError('ticket_scope')
        if identity['role'] != 'operator' and result.user_id != identity['user_id']:
            raise ValueError('ticket_owner')
    else:
        result = StatusResult.model_validate(data)
        if result.service_id != command.service_id:
            raise ValueError('service_mismatch')
    return result.model_dump(exclude_unset=True)
