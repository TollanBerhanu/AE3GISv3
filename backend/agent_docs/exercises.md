# Exercises (goals students reach in their own lab)

A tutorial shows the steps; an exercise names the goals and lets the student find the way.
Each student works in their own copy of the lab. The server checks the goals and tells
them what is met.

## How to make one

1. Read the topology (`get_topology`), and the tutorial it should follow
   (`get_tutorial`). Look at what is really on the devices with `run_in_node` if the
   lab is deployed: never write a goal about a file, service or program you haven't seen.
2. Write it whole and put it in the user's form with `draft_exercise`. Nothing is saved:
   they read it and press Save. Say so, and name what they should decide.
3. If the lab is deployed, prove it with `test_exercise`: the setup, then each goal's
   solution and check. Fix what fails and draft it again. If it isn't, offer to deploy it.
4. Once it is saved they can press **Try with an AI student…** in the exercise's ⋯ menu.
   `read_exercise` then gives you its report: rewrite what left it guessing.

## The exercise

```
{ title, instructions (Markdown: the situation and the task, not the way),
  goals: [ {id: "g1", title, kind, …} ],
  setup: { steps: [{node, command, keep}],          # before the clock starts, unseen
           traffic: [{senders, receivers, service: web|dns|modbus, pace: quiet|normal|busy}] },
  per_student: [ {name, kind: "number", min, max} | {name, kind: "code", length}
               | {name, kind: "pick", options} ],   # different for each student
  time_limit_min | null,     # going over is marked, nothing locks
  tutor_allowed,             # the AI tutor while they work
  results_at_submit }        # like an exam: nothing says what is right until they submit
```

Devices are always ids (`[brackets]` in get_topology), never names.

| kind | met by | fields |
|---|---|---|
| `check` | the server looking in the lab | `check`, `hold`, `solution` |
| `answer` | a short answer that matches one accepted answer (case and spaces don't count) | `answers` |
| `choice` | picking every right choice and no other | `choices`, `answers` (the right ones, word for word) |
| `written` | the instructor reading it | |

Every goal can have a `hint` (they open it when stuck, and the instructor sees that), an
`explanation` (shown once it is met or submitted: why, not just what) and, for a check, a
`solution`: the commands that meet it, which only the test runs.

**Checks.** `{type: "reach", node, to, port?, blocked?}`: `node` can (or with `blocked`
can't) reach `to`, on a TCP port or by ping. `{type: "command", node, command, contains?}`:
the command ends with exit code 0, or prints `contains`. Error messages don't count as
printed; end the command with `2>&1` if they should.

- Check the result, not the way: that a page answers on port 8080, not that one program is
  running. Any honest way to get there should count.
- A check must fail before the work and pass after it. One that passes from the start proves
  nothing, unless it is there so that they don't break something: then set `hold`, which
  looks again at Submit.
- A command check runs by itself in a fresh shell on the device, with what its image has.
  Keep it quick and change nothing with it. Don't put the answer in something students can
  read.
- `contains` finds the text anywhere in what is printed, so a title can't promise "reads
  exactly …" on it.
- `blocked` means no connection at all. A service that is off also passes it, so pair it with
  a goal that the service still works for whoever should reach it.

**Different for each student.** `per_student` names a value, and `{{name}}` stands for it in
the instructions, the goals (titles, checks, answers, hints, solutions) and the setup's
commands: `{name: "port", kind: "number", min: 8000, max: 8999}` and a goal "Host B serves a
page on port {{port}}" whose check has `port: "{{port}}"`. Each student reads and is checked
on their own, so an answer passed on is the wrong one. Use it when the user wants that, for
what can differ without making it harder for some: a port, a file's name, a flag the setup
plants (`echo {{flag}} > /root/flag.txt`). Not in the exercise's title, which everyone shares.

**Solutions and setup** run each command in a shell of its own, to its end: start a server
with `nohup … >/dev/null 2>&1 &`, or in the setup with `keep: true`. Devices have no internet.
`pkill -f word` also kills the shell it runs in, whose own command line has the word: write
`pkill -f '[w]ord'`.

## What makes it good

- 3 to 6 goals, one thing each, that can be worked on in any order where possible.
- A title says what has to be true ("Host B serves a page on port 8080"), not "configure the
  server". Name the device, the port, the file, the exact text when the check depends on it:
  what a student can't know and can't find out is a guess, not a challenge.
- Ask at least one thing that shows they understood, not only that it works: a `choice` or a
  `written` question on why.
- An answer should have one right form, or list every form that is right ("2", "two").
- Hints point to where to look; they don't give the command.
- Don't ask what the instructions or the tutorial already say word for word.
