"""An illustrative compatibility contract, not a claim of an upstream idna bug."""
import idna

try:
    idna.encode("\U000105C0.example")
except idna.InvalidCodepoint:
    raise SystemExit(0)
except idna.IDNAError:
    raise SystemExit(1)
else:
    raise SystemExit(1)
