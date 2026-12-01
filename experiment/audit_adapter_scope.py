"""Count selected projection/validation functions. Report their boundaries alongside the totals."""
import ast,json
from pathlib import Path
ROOT=Path(__file__).parent
SCOPES={
 "ERC-20 projection and core checks":({"chainshield_core":["_read","argument_gate","verify"]},["balanceOf","allowance"]),
 "V2 reference and binding":({"run_protocol_fork":["state","reserves","output_reference","input_reference"],"check_floor_binding":["bind_floor"]},["balanceOf","allowance","getPair","getReserves","token0"]),
 "V3 registry and projection":({"run_v3_pruning":["check_deployments","exact_input_abi"],"check_spender_grouping":["maximum_key","projection","observation","swap"],"check_composed_routes":["decode_exact_output_path","payload"]},["balanceOf","allowance","factory","getPool","token0","token1","fee","liquidity"]),
 "stETH retrospective observation":({"check_steth_transfers":["read_holders","observe"]},["balanceOf","sharesOf"])}
def main():
    rows=[]
    for scope,(files,views) in SCOPES.items():
        spans=[]
        for module,names in files.items():
            lines=(ROOT/(module+".py")).read_text(encoding="utf-8-sig").splitlines()
            funcs=[n for n in ast.walk(ast.parse("\n".join(lines))) if isinstance(n,ast.FunctionDef) and n.name in names]
            assert sorted(n.name for n in funcs)==sorted(names)
            for n in funcs:
                selected=set(range(n.lineno,n.end_lineno+1))
                if ast.get_docstring(n):
                    doc=n.body[0];selected.difference_update(range(doc.lineno,doc.end_lineno+1))
                count=sum(bool(lines[i-1].strip()) and not lines[i-1].lstrip().startswith("#") for i in selected)
                spans.append(dict(module=module,function=n.name,lines=[n.lineno,n.end_lineno],count=count))
        rows.append(dict(scope=scope,loc=sum(s["count"] for s in spans),views=views,spans=spans))
    (ROOT/"results/adapter_audit.json").write_text(json.dumps(rows,indent=2))
    print([(r["scope"],r["loc"],len(r["views"])) for r in rows])
if __name__=="__main__":main()

