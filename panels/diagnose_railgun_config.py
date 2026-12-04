"""Classify account email configuration without printing any Secret values."""
import json
import os
import re

from glados_common import EMAIL


def classify(account):
    if not isinstance(account, dict):
        return "account_not_object"
    if "email" not in account:
        return "email_field_missing"
    value = account["email"]
    if value is None:
        return "email_is_null"
    if not isinstance(value, str):
        return "email_type_" + type(value).__name__
    value = value.strip()
    if not value:
        return "email_is_empty"
    if EMAIL.fullmatch(value) and len(account["email"]) <= 254:
        return "valid_email_format"
    if "＠" in value:
        return "email_uses_fullwidth_at"
    if "@" not in value:
        return "email_is_digits_without_at" if value.isdigit() else "email_is_text_without_at"
    if len(account["email"]) > 254:
        return "email_exceeds_254_characters"
    if value.count("@") != 1:
        return "email_has_multiple_at_characters"
    if "<" in value or ">" in value:
        return "email_has_display_name_or_angle_brackets"
    local, domain = value.split("@")
    if not local:
        return "email_missing_local_part"
    if not domain:
        return "email_missing_domain"
    if "." not in domain:
        return "email_domain_missing_dot"
    if any(char.isspace() for char in value):
        return "email_contains_internal_whitespace"
    if not value.isascii():
        return "email_contains_non_ascii_characters"
    return "email_contains_invalid_characters_or_domain_suffix"


def main():
    try:
        accounts = json.loads(os.environ["RAILGUN_ACCOUNTS_JSON"])
        if isinstance(accounts, str):
            accounts = json.loads(accounts)
        if not isinstance(accounts, list):
            raise ValueError
        for index, account in enumerate(accounts, 1):
            if isinstance(account, str):
                try:
                    account = json.loads(account)
                except ValueError:
                    pass
            result = {"account_index": index, "email_configuration": classify(account)}
            if isinstance(account, dict):
                result["cookie_present"] = isinstance(account.get("cookie"), str) and bool(account["cookie"].strip())
                # Booleans for known alternative field names; never print arbitrary keys.
                result["has_login_email_field"] = "login_email" in account
                result["has_name_field"] = "name" in account
            print("RAILGUN_CONFIG_DIAG " + json.dumps(result))
    except Exception:
        print("RAILGUN_CONFIG_DIAG configuration_parse_failed")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
