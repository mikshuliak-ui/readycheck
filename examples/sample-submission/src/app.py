# Example project with deliberate mistakes for ReadyCheck to find.
# The key below is FAKE and only exists so the secret scanner has something to catch.
API_KEY = "sk-FAKEFAKEFAKEFAKEFAKEFAKE1234"

def tip(amount: float) -> str:
    return f"Thanks for the {amount} tip!"
