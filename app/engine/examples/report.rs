//! Prints what the history of some days says: `report <folder>`. For each day who used the PC, how long they waited and for what,
//! what ended without a result, and how often the rules would have started another job.

use queue_engine::history::{Judged, Line, Record, day};
use queue_engine::journal::Journal;
use queue_engine::ticket::Why;
use std::collections::BTreeMap;

fn main() {
    let folder = std::env::args().nth(1).expect("report <folder>");
    let journal = Journal::new(folder.into(), usize::MAX, u64::MAX);
    for date in journal.days().expect("the folder") {
        let job = |line| if let Line::Job(record) = line { Some(record) } else { None };
        let records: Vec<Record> = journal.read(&date).into_iter().filter_map(job).collect();
        let sum = day(records.iter(), &[], 0);
        println!("{date}: {} jobs, {} ended without a word", records.len(), sum.unknown);
        for one in &sum.projects {
            let wait = |wait: Option<i64>| wait.map_or("?".into(), |wait| wait.to_string());
            let (usual, longest) = (wait(one.usual_wait), wait(one.longest_wait));
            println!(
                "  {:<12} {:>3} %  {:>4} runs, waits {usual} s, at most {longest} s",
                one.project, one.percent, one.runs
            );
        }
        let mut reasons: BTreeMap<Why, i64> = BTreeMap::new();
        for (why, seconds) in records.iter().flat_map(|record| &record.waited_for) {
            *reasons.entry(*why).or_default() += seconds / 60;
        }
        println!("  waited for, in minutes: {reasons:?}");
        println!("  without a result: {:?}", sum.lost);
        println!("  the rules judged {} starts and would have made {} of them", sum.judged, sum.same);
        let mut others: BTreeMap<(&str, &str), usize> = BTreeMap::new();
        for record in &records {
            if let Some(Judged::Instead(project, _)) = &record.rules {
                *others.entry((&record.project, project)).or_default() += 1;
            }
        }
        for ((real, rules), count) in others {
            println!("    {count} times {real} started where the rules had one of {rules}");
        }
        let early: Vec<i64> = records.iter().filter_map(|record| Some(record.started? - record.rules_start?)).collect();
        if !early.is_empty() {
            let sum: i64 = early.iter().sum();
            println!(
                "  {} would have started earlier by the rules, by {} s on average",
                early.len(),
                sum / early.len() as i64
            );
        }
    }
}
