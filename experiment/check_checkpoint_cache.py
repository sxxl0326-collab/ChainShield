"""Compare cold and hash-keyed read caches around three distinct Router02 calls."""
from pathlib import Path
from time import perf_counter
import json
from statistics import median
from eth_abi import encode
from check_floor_binding import execute, ROOT, ROUTER, TOKENS, WALLET, TYPES, SELECTOR
from run_historical import RPC,rpc
from run_protocol_fork import BLOCK,BLOCK_HASH,output_reference

def trial(cached):
    cache={};answers=[];counts=[];elapsed=[]
    start=perf_counter()
    header=rpc(RPC,"eth_getBlockByNumber",[hex(BLOCK),False])
    assert header["hash"][2:]==BLOCK_HASH
    tag=hex(BLOCK)
    paths=[["WETH","USDC"],["WETH","DAI"],["WETH","USDC","DAI"]]
    for path in paths:
        tic=perf_counter();count=1;readvalues=[]
        for token in path:
            addr=TOKENS[token]
            key=(BLOCK_HASH,"eth_getCode",addr)
            if not cached or key not in cache:
                cache[key]=rpc(RPC,"eth_getCode",[addr,tag]);count+=1
            assert len(cache[key])>2;readvalues.append(len(cache[key]))
        reserves=[]
        pairs=json.loads((ROOT/"block_drift/manifest.json").read_text())["pool_addresses"]
        for first,last in zip(path,path[1:]):
            address=pairs["/".join(sorted((first,last)))]
            key=(BLOCK_HASH,"eth_getStorageAt",address,8)
            if not cached or key not in cache:
                cache[key]=int(rpc(RPC,"eth_getStorageAt",[address,"0x8",tag]),16);count+=1
            value=cache[key];mask=(1<<112)-1
            pair=(value & mask,(value>>112) & mask)
            reserves.append(pair if TOKENS[first].lower()<TOKENS[last].lower() else pair[::-1])
        data=SELECTOR+encode(TYPES,[10**16,0,[TOKENS[t] for t in path],WALLET,2**32-1])
        output=execute(data,BLOCK)
        assert output==output_reference(10**16,reserves) and output>0
        answers.append([readvalues,output]);counts.append(count);elapsed.append(perf_counter()-tic)
    end=rpc(RPC,"eth_getBlockByNumber",[tag,False])
    assert end["hash"]==header["hash"]
    return dict(cached=cached,seconds=perf_counter()-start,per_attempt=elapsed,rpc_calls=sum(counts)+2,
                per_attempt_calls=counts,results=answers)

def main():
    runs=[]
    for i in range(4):
        for cached in ((False,True) if i%2==0 else (True,False)):
            runs.append(trial(cached))
            assert runs[-1]["results"]==runs[0]["results"]
    (ROOT/"checkpoint_cache.json").write_text(json.dumps({"block":BLOCK,"hash":BLOCK_HASH,"runs":runs},indent=2))
    print([(v, median(r["seconds"] for r in runs if r["cached"]==v)) for v in (False,True)])
if __name__=="__main__":main()

