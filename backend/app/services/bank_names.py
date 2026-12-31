"""The bank an employee is paid at. The name of the account holder is easily typed where the bank's name belongs, so it is
refused on the record, and where it is already there the bank is told from the IFSC instead: its first four letters."""
from fastapi import HTTPException

BANKS = {
    "SBIN": "State Bank of India", "HDFC": "HDFC Bank", "ICIC": "ICICI Bank", "UTIB": "Axis Bank", "KKBK": "Kotak Mahindra Bank",
    "PUNB": "Punjab National Bank", "BARB": "Bank of Baroda", "CNRB": "Canara Bank", "UBIN": "Union Bank of India", "IDIB": "Indian Bank",
    "IOBA": "Indian Overseas Bank", "BKID": "Bank of India", "CBIN": "Central Bank of India", "MAHB": "Bank of Maharashtra", "UCBA": "UCO Bank",
    "PSIB": "Punjab & Sind Bank", "YESB": "Yes Bank", "IDFB": "IDFC First Bank", "INDB": "IndusInd Bank", "IBKL": "IDBI Bank",
    "FDRL": "Federal Bank", "KVBL": "Karur Vysya Bank", "KARB": "Karnataka Bank", "SIBL": "South Indian Bank", "CIUB": "City Union Bank",
    "TMBL": "Tamilnad Mercantile Bank", "RATN": "RBL Bank", "BDBL": "Bandhan Bank", "AUBL": "AU Small Finance Bank",
    "IPOS": "India Post Payments Bank", "AIRP": "Airtel Payments Bank",
}


def is_own_name(bank, first_name, last_name):
    """Whether what is given as the bank is the person's own name, in any order or case."""
    words = lambda text: sorted((text or "").replace(".", " ").lower().split())
    return bool(words(bank)) and words(bank) == words("%s %s" % (first_name or "", last_name or ""))


def bank_of(emp):
    """The bank's name to print for an employee; empty when it is not known."""
    if not is_own_name(emp.bank_name, emp.first_name, emp.last_name):
        return emp.bank_name or ""
    return BANKS.get((emp.bank_ifsc or "").strip().upper()[:4], "")


def refuse_own_name(bank, first_name, last_name):
    if is_own_name(bank, first_name, last_name):
        raise HTTPException(status_code=400, detail="Bank name is the person's own name. Give the name of the bank, like State Bank of India.")
