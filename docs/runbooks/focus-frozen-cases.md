# Cases the account switch froze with focused review off

Before migration 0092 a case whose own switch had never been pressed followed the expert's account default, so changing "Focus on the issues in my new cases" changed cases already under way. The migration then saved on each case the default as it stood that day. A case where the expert had confirmed the issues, was left **off**, and whose own switch nobody has pressed may have lost its "What I reviewed" paragraphs when a report was rebuilt (finding BLOCKS-002, pull request #441).

This lists those cases. It only reads, and returns ids, the case's status and a date: no names, labels or case text (rule 6). Run it in the cell's database as its owner (the Supabase SQL editor).

```sql
begin transaction isolation level repeatable read, read only;

select c.id as case_id, c.organisation_id, c.status, min(v.created_at)::date as focus_confirmed_on
  from app.cases c
  join app.focus_versions v on v.case_id = c.id
  join app.focus_case_choices f on f.case_id = c.id
 where not f.enabled
   and c.status <> 'deleted'
   and not exists (select 1 from app.audit_log a
                    where a.case_id = c.id and a.action = 'focus.choice_changed')
 group by c.id, c.organisation_id, c.status
 order by focus_confirmed_on, c.id;

commit;
```

What to do with a case on the list: tell the expert, in a message with no patient or case details, that focused review is off for that case and that they can switch it on from the case's own screen. Support never switches it for them.
