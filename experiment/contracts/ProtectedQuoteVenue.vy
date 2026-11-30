#pragma version 0.4.3

interface Token:
    def transfer(recipient: address, amount: uint256) -> bool: nonpayable
    def transferFrom(owner: address, recipient: address, amount: uint256) -> bool: nonpayable

INPUT: immutable(address)
OUTPUT: immutable(address)
OPERATOR: immutable(address)
rate_bps: public(uint256)
service_fee: public(uint256)
available_output: public(uint256)

@deploy
def __init__(input_token: address, output_token: address):
    INPUT = input_token
    OUTPUT = output_token
    OPERATOR = msg.sender

@external
def set_terms(rate: uint256, fee: uint256, available: uint256):
    assert msg.sender == OPERATOR
    assert rate <= 11000
    self.rate_bps = rate
    self.service_fee = fee
    self.available_output = available

@external
def exchange(amount: uint256, recipient: address, minimum_output: uint256):
    received: uint256 = amount * self.rate_bps // 10000
    assert received >= minimum_output
    assert received <= self.available_output
    assert extcall Token(INPUT).transferFrom(msg.sender, self, amount + self.service_fee)
    if received > 0:
        assert extcall Token(OUTPUT).transfer(recipient, received)
