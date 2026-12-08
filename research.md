# What the standards say, and what this file takes from them

Four sources, read before the rules were revised. Each is cited so a rule can point at something older than this repository.

## Sources

1. **George Orwell, Politics and the English Language (1946).** Six rules, quoted from the essay: never use a metaphor or figure of speech you are used to seeing in print; never use a long word where a short one will do; if it is possible to cut a word out, cut it out; never use the passive where you can use the active; never use a foreign phrase, a scientific word or a jargon word if an everyday English equivalent exists; break any of these rules sooner than say anything outright barbarous. Source: https://www.orwell.ru/library/essays/politics/english/e_polit

2. **ISO 24495-1:2023, Plain language, Part 1.** Four governing principles: readers get what they need (relevant), readers can easily find what they need (findable), readers can easily understand what they find (understandable), readers can easily use the information (usable). Its guideline headings under the third principle name the craft directly: choose familiar words, write clear sentences, write concise sentences, write clear and concise paragraphs, project a respectful tone. Under the second: use headings to help readers predict what comes next. Source: https://www.iso.org/standard/78907.html and the standard's preview at https://cdn.standards.iteh.ai/samples/78907/d194fac21d6a45f38bfcfec9657f7498/ISO-24495-1-2023.pdf

3. **ASD-STE100 Simplified Technical English.** A controlled language of 53 writing rules and an approved dictionary of about 900 words. The rules that bear on anything here: use the active voice; write short sentences, no more than 20 words in a procedure and 25 in descriptive text; do not omit parts of the sentence such as the verb, the subject or the article to make the text shorter; write one instruction per sentence; write only one topic per paragraph; do not write more than six sentences in a paragraph; use vertical lists for complex text; use an approved word in one part of speech with one meaning. Source: https://en.wikipedia.org/wiki/Simplified_Technical_English

4. **PlainLanguage.gov, the United States federal plain language guidance.** Its first demand is that content be written for its specific audience, and the Plain Writing Act of 2010 makes that a legal requirement for public content. Source: https://www.plainlanguage.gov/guidelines/ and the archived guidelines at https://github.com/GSA/plainlanguage.gov

## What the file takes

The rules written in this repository came from real drafts that failed, so most of them are about operands, referents and branch structure, which the standards do not reach. The standards also state rules this file was missing, and those entered.

- **One action per sentence** from the STE rule of one instruction per sentence, and ISO's write clear sentences.
- **A sentence length budget** from the STE numbers, 25 words for description. It is a proxy, not a measurement of clarity, but it catches a sentence that has quietly become three.
- **An everyday word**, from Orwell's fifth and ISO's choose familiar words. This one pulls against `native-vocabulary`, so the file says which wins: the system's name is not jargon, it is the name.
- **No stock figure of speech**, from Orwell's first. This is the rule the standards state and this session's faults do not, so it is new here.
- **Vertical lists for parallel items**, from the STE list rule. Three or more parallel things in a sentence become a list.

A few existing rules gained a source and a sharper test. `short-paragraphs` now carries the six-sentence ceiling. `assert-dont-ask` now carries ISO's purpose for a heading, which is to let a reader predict what comes next. `compression-shares-never-drops` now carries the STE warning against shortening by omission, which is the same fault named from the other end.

## What the file declines

Orwell's first rule, taken literally, forbids every familiar metaphor, which is more than these rules need and more than English allows. The rule enters as a narrower one: a figure of speech that hides what the thing does.

His sixth rule is not a rule but the order of precedence between them, so it lives above the list rather than in it.

ISO's four principles are about a whole document, and these rules are about sentences. The principles are recorded here and not turned into rules, because a rule you cannot test on a sentence is a slogan.
