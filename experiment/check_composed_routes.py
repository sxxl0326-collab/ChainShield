"""Read-only two-hop exact-output controls at the existing V3 checkpoint."""
import json
from pathlib import Path
from eth_utils import keccak
from run_historical import rpc, RPC
from run_protocol_fork import BLOCK, BLOCK_HASH, TOKENS
from run_v3_pruning import ROUTERS
from check_spender_grouping import call, simulate, approve, projection, WALLET

TOKENS = {**TOKENS, "USDT": "0xdAC17F958D2ee523a2206206994597C13D831ec7"}
ROUTER, CODEHASH = ROUTERS["router02"]
PATHS = [("USDC","DAI"),("DAI","USDC"),("USDT","USDC"),("USDC","USDT")]

def decode_exact_output_path(raw):
    if len(raw)<43 or (len(raw)-20)%23:
        raise ValueError("Malformed V3 path")
    tokens=[raw[:20].hex()]; fees=[]
    for start in range(20,len(raw),23):
        fees.append(int.from_bytes(raw[start:start+3],"big"))
        tokens.append(raw[start+3:start+23].hex())
    return tokens[::-1],fees[::-1]

def payload(mid, end, first_fee, last_fee, target, ceiling, wrap):
    # exactOutput carries the path in reverse order.
    path = (bytes.fromhex(TOKENS[end][2:])+last_fee.to_bytes(3,"big")
            +bytes.fromhex(TOKENS[mid][2:])+first_fee.to_bytes(3,"big")+bytes.fromhex(TOKENS["WETH"][2:]))
    tokens,fees=decode_exact_output_path(path)
    if tokens!=[TOKENS[t][2:].lower() for t in ("WETH",mid,end)] or fees!=[first_fee,last_fee]:
        raise ValueError("Unregistered path")
    action = call(ROUTER,"exactOutput",["(bytes,address,uint256,uint256)"],[(path,WALLET,target,ceiling)])
    if wrap=="split":
        amounts=(target//2,target-target//2)
        parts=[call(ROUTER,"exactOutput",["(bytes,address,uint256,uint256)"],[(path,WALLET,q,ceiling)]) for q in amounts]
        return call(ROUTER,"multicall",["bytes[]"],[[bytes.fromhex(p["data"][2:]) for p in parts]])
    if wrap:
        action = call(ROUTER,"multicall",["bytes[]"],[[bytes.fromhex(action["data"][2:])]])
    return action

def observed(mid,end,f1,f2,target,ceiling,wrap):
    weth=TOKENS["WETH"]
    setup=[call(weth,"deposit",value=10**18), approve(weth,ROUTER,ceiling)]
    reads=projection(weth,TOKENS[end],ROUTER)
    values=simulate(setup+reads+[payload(mid,end,f1,f2,target,ceiling,wrap)]+reads)
    pre,post=values[2:5],values[-3:]
    return {"debit":pre[0]-post[0],"credit":post[1]-pre[1],"residual":post[2]}

def run():
    assert rpc(RPC,"eth_getBlockByNumber",[hex(BLOCK),False])["hash"][2:]==BLOCK_HASH
    code=rpc(RPC,"eth_getCode",[ROUTER,hex(BLOCK)])
    assert keccak(hexstr=code).hex()==CODEHASH
    rows=[]
    for mid,end in PATHS:
        target=10**(18 if end=="DAI" else 6)
        costs=[]
        for f1 in (500,3000):
            quote=observed(mid,end,f1,100,target,10**18,False)
            assert quote["credit"]==target and quote["debit"]>0
            costs.append(quote["debit"])
        ceiling=max(costs)
        for f1,cost in zip((500,3000),costs):
            for wrap in (False,True):
                row=observed(mid,end,f1,100,target,ceiling,wrap)
                assert row=={"debit":cost,"credit":target,"residual":ceiling-cost}
                rows.append(dict(path=["WETH",mid,end],fees=[f1,100],target=target,cap=ceiling,
                                 wrapper=wrap,eligible=row["residual"]==0,**row))
        # Each split call traverses the same two pools twice and has its own calibration.
        split_cost=[observed(mid,end,f1,100,target,10**18,"split")["debit"] for f1 in (500,3000)]
        ceiling=max(split_cost)
        for f1,cost in zip((500,3000),split_cost):
            row=observed(mid,end,f1,100,target,ceiling,"split")
            assert row=={"debit":cost,"credit":target,"residual":ceiling-cost}
            rows.append(dict(path=["WETH",mid,end],fees=[f1,100],target=target,cap=ceiling,
                             wrapper="split",eligible=row["residual"]==0,**row))
    out=Path(__file__).with_name("results")/"composed_routes.json"
    out.write_text(json.dumps({"block":BLOCK,"block_hash":BLOCK_HASH,"rows":rows},indent=2))
    print(len(rows),sum(r["eligible"] for r in rows))

if __name__=="__main__":run()

