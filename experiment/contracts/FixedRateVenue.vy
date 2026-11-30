#pragma version 0.4.3

interface Token:
    def transfer(recipient: address, amount: uint256) -> bool: nonpayable
    def transferFrom(owner: address, recipient: address, amount: uint256) -> bool: nonpayable

INPUT: immutable(address)
OUTPUT: immutable(address)
RATE_BPS: public(immutable(uint256))

@deploy
def __init__(input_token: address, output_token: address, rate_bps: uint256):
    assert rate_bps <= 10000
    INPUT = input_token
    OUTPUT = output_token
    RATE_BPS = rate_bps

@external
def execute(amount: uint256, recipient: address):
    # A fixed quote. A delivery venue uses the same asset on both legs.
    received: uint256 = amount * RATE_BPS // 10000
    assert extcall Token(INPUT).transferFrom(msg.sender, self, amount)
    if received > 0:
        assert extcall Token(OUTPUT).transfer(recipient, received)
