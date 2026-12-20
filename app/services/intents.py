from enum import Enum


class SupportIntent(str, Enum):
    CONNECTIVITY = "connectivity"
    PAYMENT = "payment"
    ACCOUNT = "account"
    OTHER = "other"
