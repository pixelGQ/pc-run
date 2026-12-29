//! The rule book `cases/queue-cases.json`, asked case by case. Any program with these rules has to give the same answers.

use queue_engine::rules::{Limits, Owes, Pc, State, Used, decide};
use queue_engine::ticket::{Ticket, Way, Why};
use serde_json::{Map, Value};
use std::collections::BTreeMap;

const BOOK: &str = include_str!("../cases/queue-cases.json");
/// Cases for this program carry this word, or none.
const OURS: &str = "whole";

/// The first object with what the second one says besides or instead.
fn with(base: &Value, more: &Value) -> Value {
    let mut all: Map<String, Value> = base.as_object().cloned().unwrap_or_default();
    all.extend(more.as_object().cloned().unwrap_or_default());
    Value::Object(all)
}

fn job(book: &Value, said: &Value) -> Ticket {
    let whole = with(&book["defaults"]["job"], said);
    serde_json::from_value(whole).unwrap_or_else(|error| panic!("{said}: {error}"))
}

fn jobs(book: &Value, list: &Value) -> Vec<Ticket> {
    list.as_array().into_iter().flatten().map(|said| job(book, said)).collect()
}

fn state(book: &Value, case: &Value) -> State {
    let pc: Pc = serde_json::from_value(with(&book["defaults"]["pc"], &case["pc"])).expect("pc");
    let limits: Limits = serde_json::from_value(with(&book["limits"], &case["limits"])).expect("limits");
    let used: Vec<Used> =
        serde_json::from_value(case.get("used").cloned().unwrap_or(Value::Array(vec![]))).expect("used");
    State {
        limits,
        pc,
        running: jobs(book, &case["running"]),
        waiting: jobs(book, &case["waiting"]),
        used,
        owes: if case["late_is_due"] == true { Owes::Any } else { Owes::Nothing },
        checks_in_a_row: case["checks_in_a_row"].as_u64().unwrap_or(0) as u32,
        booking_ended_s: case["booking_ended_s"].as_i64(),
        bookings_today_s: case["bookings_today_s"].as_i64().unwrap_or(0),
        by_day: case["by_day"].as_bool().unwrap_or(false),
    }
}

#[test]
fn the_rule_book() {
    let book: Value = serde_json::from_str(BOOK).expect("the book");
    assert_eq!(book["protocol"], 1);
    let (mut asked, mut wrong) = (0, Vec::new());
    for case in book["cases"].as_array().expect("cases") {
        if case["only"].as_str().is_some_and(|only| only != OURS) {
            continue;
        }
        asked += 1;
        let (expect, decision) = (&case["expect"], decide(&state(&book, case)));
        let mut say = |what: &str, wanted: String, got: String| {
            if wanted != got {
                wrong.push(format!("{}: {what} should be {wanted}, is {got} ({})", case["name"], case["because"]));
            }
        };
        let start = decision.start.as_ref();
        say("start", format!("{:?}", expect["start"].as_str()), format!("{:?}", start.map(|start| &*start.id)));
        let trial = expect["on_trial"].as_bool().unwrap_or(false);
        say("on_trial", trial.to_string(), start.is_some_and(|start| start.on_trial).to_string());
        if let Some(order) = expect["order"].as_array() {
            let order: Vec<&str> = order.iter().filter_map(Value::as_str).collect();
            say("order", format!("{order:?}"), format!("{:?}", decision.order));
        }
        let why: BTreeMap<String, Why> =
            serde_json::from_value(expect.get("why").cloned().unwrap_or(Value::Object(Map::new()))).expect("why");
        for (id, word) in why {
            say(&format!("why {id}"), format!("{:?}", Some(word)), format!("{:?}", decision.why.get(&id).copied()));
        }
        // Nobody waits without a reason, and who starts has none.
        for id in &decision.order {
            let starts = start.is_some_and(|start| start.id == *id);
            say(&format!("a reason for {id}"), (!starts).to_string(), decision.why.contains_key(id).to_string());
        }
    }
    assert!(wrong.is_empty(), "{} of {asked} cases:\n{}", wrong.len(), wrong.join("\n"));
    assert!(asked >= 20);
}

#[test]
fn the_numbers_of_the_book_are_the_first_values() {
    let book: Value = serde_json::from_str(BOOK).expect("the book");
    assert_eq!(serde_json::from_value::<Limits>(book["limits"].clone()).expect("limits"), Limits::default());
    assert_eq!(job(&book, &Value::Null), Ticket::default());
}

#[test]
fn two_checks_for_a_merge_per_chat_and_one_urgent_job_per_project() {
    let job = |id: &str, tree: &str, way: Way| Ticket {
        id: id.into(),
        project: "a".into(),
        tree: tree.into(),
        way,
        ..Ticket::default()
    };
    let mut state = State {
        running: vec![job("1", "a1", Way::First)],
        waiting: vec![job("2", "a2", Way::First)],
        ..State::default()
    };
    assert_eq!(state.way_for("a", "a1", Way::First), Way::First);
    state.waiting.push(job("3", "a1", Way::First));
    assert_eq!(state.way_for("a", "a1", Way::First), Way::Ordinary);
    assert_eq!(state.way_for("a", "a2", Way::First), Way::First);
    assert_eq!(state.way_for("a", "a1", Way::Urgent), Way::Urgent);
    state.waiting.push(job("4", "a2", Way::Urgent));
    assert_eq!(state.way_for("a", "a1", Way::Urgent), Way::Ordinary);
    assert_eq!(state.way_for("b", "a1", Way::Urgent), Way::Urgent);
}
