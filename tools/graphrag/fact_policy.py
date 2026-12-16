"""Shared fact validity and source policy; server attestations are out of band."""
import hashlib
import json
from datetime import date

ENUMS = {
    'enterprise.operating_status': {'ACTIVE', 'SUSPENDED', 'CLOSED'},
    'enterprise.legal_form': {'INDIVIDUAL_BUSINESS', 'CORPORATION'},
    'enterprise.succession_status': {'NOT_STARTED', 'IN_PROGRESS', 'COMPLETED'},
    'enterprise.succession_intent': {'INTENDED', 'NOT_INTENDED'},
    'enterprise.listing_status': {'LISTED', 'UNLISTED'},
    'research_org.kind': {'RESEARCH_INSTITUTE', 'DEDICATED_DEPARTMENT'},
    'business_site.building_use': {'FACTORY', 'MANUFACTURING_PREMISES', 'OTHER'},
}
DECLARED_SOURCES = ('APPLICANT_DECLARATION', 'GOVERNMENT_VERIFICATION')


def validate_fact(fact, today, *, accepted_sources, verified_hashes=frozenset()):
    if type(today) is not date or not isinstance(fact, dict):
        return 'invalid reference date or fact type'
    source = fact.get('source_kind')
    if source not in accepted_sources:
        return 'fact source is not accepted by binding'
    if source == 'GOVERNMENT_VERIFICATION':
        digest = hashlib.sha256(json.dumps(fact, sort_keys=True, default=str).encode()).hexdigest()
        if digest not in verified_hashes:
            return 'government source is not server-attested'
    if fact.get('state') != 'PROVIDED':
        return 'fact state unresolved'
    allowed = ENUMS.get(fact.get('fact_id'))
    if allowed is not None and (type(fact.get('value')) is not str or fact['value'] not in allowed):
        return 'invalid enum fact value'
    if fact.get('fact_id') in ('enterprise.tax_arrears.national', 'enterprise.tax_arrears.local') and type(fact.get('value')) is not bool:
        return 'invalid tax boolean value'
    # Certificate dates describe whether the credential itself is current.
    # Fact-validity dates describe how long this recorded assertion is trusted.
    keys = ('fact_valid_from', 'fact_valid_until') if fact.get('fact_id', '').startswith('certification.') else ('valid_from', 'valid_until')
    bounds = []
    for key in keys:
        value = fact.get(key)
        try:
            bounds.append(date.fromisoformat(str(value)) if value is not None else None)
        except (ValueError, TypeError):
            return 'malformed fact validity date'
    start, end = bounds
    if start and end and end < start:
        return 'conflicting fact validity interval'
    if (start and today < start) or (end and today > end):
        return 'fact validity does not cover reference date'
    return None
