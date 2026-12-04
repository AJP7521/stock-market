# Prompt 18A · Assistant tool: definitions of long, short, wait and the other actions

~~~text
does the application have a read decision rules and chart assess tool?
~~~

~~~text
I want to incorporate a tool that processes the definition of long, short, and wait operations. For example "What
does Wait mean." I also want an assess chart tool that sends the captured chart to a decision API and returns its
assessment. Give me a plan for how you will do this.
~~~

~~~text
Adjust the plan
~~~

~~~text
Start 18A
~~~

Decision made with the student: split the work. **18A** is the definitions tool only. **18B** (the `assess_chart`
tool: the assistant pauses, the browser captures the chart, `decide_image()` assesses it, the loop resumes) follows
only after 18A passes.

## Scope chosen for this step

- A new read-only assistant tool, `get_action_definitions`, with an optional `term`. It returns every meaning of the
  term in the app, because the same word means different things in different places. "wait", for example:
  - **chart signal** (image-only decision, Prompt 16E): no change can be determined (equal closes, unclear or
    stale evidence, unknown position)
  - **SMA crossover rule** (`automation.rule_action`, Prompt 17A): no crossover and no shares held
  - **analyst decision** (Prompt 10): stay flat and do nothing
  - **assistant recommendation** (Prompt 18): do nothing now; no order
- Terms: long, short, wait, hold, exit, buy, sell, close. Each entry gives the context, the definition, the component
  that uses it and whether it can place a paper order (`short` never can: the simulator is long-only). Without a
  term, all terms are returned.
- The definitions are read from the constants the app already uses (`image_decisions.SIGNAL_QUESTION`,
  `decisions.ACTIONS`); the rule and assistant entries sit beside `rule_action` and `ACTIONS`. No model call, nothing
  written to SQLite.
- The instructions tell Claude to use the tool when asked what an action means and to say which context each
  meaning belongs to.
- Test double: a question with "mean", "define" or "definition" calls the tool and lists the meanings.
- No schema change, no new route, no frontend change, no new dependency.
