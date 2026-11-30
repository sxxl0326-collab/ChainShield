#pragma version 0.4.3

# Fixed-supply token for the in-memory experiment. All values are base units.
balanceOf: public(HashMap[address, uint256])
allowance: public(HashMap[address, HashMap[address, uint256]])

event Transfer:
    sender: indexed(address)
    recipient: indexed(address)
    amount: uint256

event Approval:
    owner: indexed(address)
    spender: indexed(address)
    amount: uint256

@deploy
def __init__(owner: address, supply: uint256):
    self.balanceOf[owner] = supply

@internal
def _move(sender: address, recipient: address, amount: uint256):
    self.balanceOf[sender] -= amount
    self.balanceOf[recipient] += amount
    log Transfer(sender=sender, recipient=recipient, amount=amount)

@external
def transfer(recipient: address, amount: uint256) -> bool:
    self._move(msg.sender, recipient, amount)
    return True

@external
def approve(spender: address, amount: uint256) -> bool:
    self.allowance[msg.sender][spender] = amount
    log Approval(owner=msg.sender, spender=spender, amount=amount)
    return True

@external
def transferFrom(owner: address, recipient: address, amount: uint256) -> bool:
    self.allowance[owner][msg.sender] -= amount
    self._move(owner, recipient, amount)
    return True
