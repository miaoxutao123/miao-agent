//! Private JSON-RPC stdio. Only the orchestrator owns this pipe.
mod jobs;
#[cfg(test)]
mod tests;
mod workspace;

use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::{self, BufRead, Read, Write};
use std::time::{Duration, Instant};
use workspace::Workspace;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rpc {
    jsonrpc: String,
    id: u64,
    method: String,
    params: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Prepare {
    operation_id: String,
    name: String,
    arguments: Value,
}

struct Pending {
    op: Prepare,
    ticket: String,
    since: Instant,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Execute {
    operation_id: String,
    ticket: String,
    approved: bool,
}

fn dispatch(
    ws: &Workspace,
    pending: &mut Option<Pending>,
    rpc: Rpc,
) -> Result<Value, &'static str> {
    if rpc.jsonrpc != "2.0" {
        return Err("bad_version");
    }
    match rpc.method.as_str() {
        "initialize" => {
            ws.initialize(rpc.params)?;
            Ok(json!({"protocol":"miao.tools.v1","tools":workspace::NAMES}))
        }
        "tools.prepare" => {
            pending.take();
            let ticket = format!("{:x}", Sha256::digest(rpc.params.to_string().as_bytes()));
            let op: Prepare = serde_json::from_value(rpc.params).map_err(|_| "bad_params")?;
            if op.operation_id.is_empty()
                || !workspace::NAMES.contains(&op.name.as_str())
                || !op.arguments.is_object()
            {
                return Err("bad_operation");
            }
            let needs_approval = workspace::mutating(&op.name);
            *pending = Some(Pending {
                op,
                ticket: ticket.clone(),
                since: Instant::now(),
            });
            Ok(json!({"ticket":ticket,"requires_approval":needs_approval}))
        }
        "tools.execute" => {
            let saved = pending.take().ok_or("no_pending_operation")?;
            let cmd: Execute = serde_json::from_value(rpc.params).map_err(|_| "bad_params")?;
            if saved.since.elapsed() > Duration::from_secs(10)
                || cmd.ticket != saved.ticket
                || cmd.operation_id != saved.op.operation_id
            {
                return Err("stale_or_mismatched");
            }
            if workspace::mutating(&saved.op.name) && !cmd.approved {
                return Err("approval_required");
            }
            ws.run(&saved.op.operation_id, &saved.op.name, saved.op.arguments)
        }
        _ => Err("no_method"),
    }
}

fn main() -> io::Result<()> {
    let mut args = std::env::args_os().skip(1);
    let root = args.next().ok_or(io::ErrorKind::InvalidInput)?;
    let python = args.next().ok_or(io::ErrorKind::InvalidInput)?;
    let ws = Workspace::new(root.into(), python.into())?;
    let mut pending = None;
    let mut reader = io::stdin().lock();
    let mut out = io::stdout().lock();
    loop {
        let mut line = Vec::new();
        if reader
            .by_ref()
            .take(1_048_577)
            .read_until(b'\n', &mut line)?
            == 0
        {
            return Ok(());
        }
        if line.len() > 1_048_576 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let mut id = Value::Null;
        let result = match serde_json::from_slice::<Rpc>(&line) {
            Ok(request) => {
                id = json!(request.id);
                dispatch(&ws, &mut pending, request)
            }
            Err(_) => Err("bad_json"),
        };
        let reply = match result {
            Ok(value) => json!({"jsonrpc":"2.0","id":id,"result":value}),
            Err(e) => json!({"jsonrpc":"2.0","id":id,"error":{"code":-32000,"message":e}}),
        };
        writeln!(out, "{reply}")?;
        out.flush()?;
    }
}
