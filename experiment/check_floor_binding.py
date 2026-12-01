"""Confirm Router02 floor binding by read-only execution at archived blocks."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
from eth_abi import encode, decode
from eth_utils import keccak
from run_historical import rpc, RPC, mapping_slot, WETH
from run_protocol_fork import TOKENS, ROUTER

ROOT=Path(__file__).with_name("results")
WALLET="0x1111111111111111111111111111111111111111"
TYPES=["uint256","uint256","address[]","address","uint256"]
SELECTOR=keccak(text="swapExactTokensForTokens(uint256,uint256,address[],address,uint256)")[:4]
SLOTS=[mapping_slot(WALLET,3),mapping_slot(ROUTER,mapping_slot(WALLET,4))]
OVERRIDE={WALLET:{"balance":hex(10**20),"nonce":"0x0","code":"0x"},
          WETH:{"stateDiff":{s:f"0x{10**19:064x}" for s in SLOTS}}}

def bind_floor(to, data, minimum):
    if to.lower()!=ROUTER.lower() or data[:4]!=SELECTOR or minimum<0:
        raise ValueError("Unsupported router, selector or floor")
    fields=list(decode(TYPES,data[4:]))
    if encode(TYPES,fields)!=data[4:]:
        raise ValueError("Noncanonical payload")
    fields[1]=max(fields[1],minimum)
    return SELECTOR+encode(TYPES,fields)

def execute(data,block):
    call={"from":WALLET,"to":ROUTER,"gas":hex(500000),"data":"0x"+data.hex()}
    try:
        response=rpc(RPC,"eth_call",[call,hex(block),OVERRIDE])
    except RuntimeError as err:
        if "INSUFFICIENT_OUTPUT_AMOUNT" in str(err): return None
        raise
    return decode(["uint256[]"],bytes.fromhex(response[2:]))[0][-1]

def checked(row):
    amount=row["input"];minimum=row["initial_output"];base=row["base"]
    loose=SELECTOR+encode(TYPES,[amount,0,[TOKENS[x] for x in row["path"]],WALLET,2**32-1])
    initial=execute(loose,base)
    if initial is None or initial<minimum:
        raise ValueError("Original candidate failed at preview")
    bound=bind_floor(ROUTER,loose,minimum)
    assert bind_floor(ROUTER,bound,minimum-1)==bound
    # Re-verify the exact bytes whose hash is handed to the example signing boundary.
    at_preview=execute(bound,base)
    assert at_preview==minimum
    later=base+row["lag"]
    original=execute(loose,later);protected=execute(bound,later)
    assert original==row["future_output"] and protected==(original if original>=minimum else None)
    return dict(base=base,lag=row["lag"],path=row["path"],amount=amount,minimum=minimum,
                original_preview=initial,preview=at_preview,loose=original,bound=protected,payload_hash=keccak(bound).hex())

def run():
    rows=[json.loads(s) for s in (ROOT/"block_drift/quotes.jsonl").read_text().splitlines()]
    rows=[r for r in rows if r["lag"]==500]
    assert len(rows)==288
    path=ROOT/"block_drift/floor_binding.jsonl"
    prior=[json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []
    # Upgrade earlier paired rows by executing just the original preview call.
    def add_preview(r):
        if "original_preview" in r: return r
        loose=SELECTOR+encode(TYPES,[r["amount"],0,[TOKENS[x] for x in r["path"]],WALLET,2**32-1])
        value=execute(loose,r["base"])
        assert value==r["preview"] and value>=r["minimum"]
        return dict(r,original_preview=value)
    if any("original_preview" not in r for r in prior):
        with ThreadPoolExecutor(5) as pool: prior=list(pool.map(add_preview,prior))
        temp=path.with_suffix(".pending")
        temp.write_text("".join(json.dumps(r)+"\n" for r in prior),encoding="utf8")
        os.replace(temp,path)
    key=lambda r:(r["base"],tuple(r["path"]),r.get("amount",r.get("input")))
    done={key(r) for r in prior}
    with ThreadPoolExecutor(5) as pool,path.open("a",encoding="utf8") as log:
        for result in pool.map(checked,(r for r in rows if key(r) not in done)):
            log.write(json.dumps(result)+"\n");log.flush();prior.append(result)
    assert len({key(r) for r in prior})==len(prior)==288
    print(len(prior),sum(r["loose"]<r["minimum"] for r in prior),sum(r["bound"] is None for r in prior))

if __name__=="__main__":run()

