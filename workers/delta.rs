//! Independent one-shot verifier for ordinal comparison frames. No external crates.
#![forbid(unsafe_code)]
use std::collections::{HashMap, HashSet};
use std::io::{self, Read};
use std::process::ExitCode;
use std::time::{Duration, Instant};

fn number(item: &str, max: u32) -> Option<u32> {
    let n: u32 = item.parse().ok()?;
    (n > 0 && n <= max && n.to_string() == item).then_some(n)
}

fn side(line: &str) -> Option<Vec<(u32, u32)>> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    if !line.is_empty() {
        for pair in line.split(' ') {
            let (k, v) = pair.split_once(':')?;
            let key = number(k, 512)?;
            if out.len() == 256 || !seen.insert(key) {
                return None;
            }
            out.push((key, number(v, 512)?));
        }
    }
    Some(out)
}

fn list(values: impl Iterator<Item = u32>) -> String {
    values
        .map(|v| format!("\"{v}\""))
        .collect::<Vec<_>>()
        .join(",")
}

fn process(text: &str, start: Instant) -> Option<String> {
    let mut lines = text.strip_suffix('\n')?.split('\n');
    let mut header = lines.next()?.split(' ');
    if header.next()? != "scope.delta/v1" {
        return None;
    }
    let id = header.next()?;
    if id.len() != 32
        || !id
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    {
        return None;
    }
    let attempt = number(header.next()?, 100)?;
    let limit = Duration::from_millis(number(header.next()?, 3_600_000)? as u64);
    let a = side(lines.next()?)?;
    let b = side(lines.next()?)?;
    if lines.next().is_some() || header.next().is_some() {
        return None;
    }
    let old: HashMap<_, _> = a.iter().copied().collect();
    let new: HashMap<_, _> = b.iter().copied().collect();
    let added = list(
        b.iter()
            .filter_map(|(k, _)| (!old.contains_key(k)).then_some(*k)),
    );
    let removed = list(
        a.iter()
            .filter_map(|(k, _)| (!new.contains_key(k)).then_some(*k)),
    );
    let changed = list(
        b.iter()
            .filter_map(|(k, v)| old.get(k).filter(|prev| *prev != v).map(|_| *k)),
    );
    if start.elapsed() >= limit {
        return None;
    }
    Some(format!(
        r#"{{"method":"scope.delta/v1","id":"{id}","attempt":{attempt},"result":{{"added":[{added}],"changed":[{changed}],"removed":[{removed}]}}}}"#
    ))
}

fn main() -> ExitCode {
    let start = Instant::now();
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    if args == ["--describe"] {
        println!(
            "{}",
            r#"{"method":"scope.delta/v1","features":["correlation","deadline","ordered","strict-result"]}"#
        );
        return ExitCode::SUCCESS;
    }
    let mut input = String::new();
    if !args.is_empty()
        || io::stdin().take(16385).read_to_string(&mut input).is_err()
        || input.len() > 16384
    {
        return ExitCode::FAILURE;
    }
    match process(&input, start) {
        Some(reply) => {
            println!("{reply}");
            ExitCode::SUCCESS
        }
        None => ExitCode::FAILURE,
    }
}
