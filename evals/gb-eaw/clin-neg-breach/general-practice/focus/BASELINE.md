# Focused review searches: the position before Stage 3

What `make eval-focus` printed on 2026-12-23, before any Stage 3 search was built. No search word was changed to help it. The words that pick a topic were corrected for two topics (below). It says which planted rows each search raised. It says nothing about real records.

## How to read it

- Counts and row ids only. A row assigned to a search that has not run is waiting for that search; it is not a miss.
- **Words.** Every missed row of the topics that ran was checked: none contains a word or short form accepted for its issue. The gap is in the pack's words, not in the search.
- **Every topic is now picked by its own issue wording.** At first two were not: the `child_fever_illness` wording picked no topic, and the `opiate_dependence` wording picked only `cauda_equina`, through "back pain". Their triggers were corrected to match the issue wording. No term was added to suit a row. Before that, 237 planted rows were raised by no search. No other topic's lines changed.
- **Meaning** is the whole-page search, as it was then. Here each row is a page of its own, which is kinder to it than a real page with several entries.
- Every word setup offers is taken as accepted by the expert. The rows have no extracted facts, so a topic's fact kinds play no part.
- The ordinary entries repeat across topics, so irrelevant rows raised in several topics may be the same text.

## All topics

```
all 29 bundles
  words, relevant_negative: raised 31, missed 10
  words, abbreviation: raised 34, missed 7
  words, old_outside_period: raised 14, missed 27
  words, family_or_past_history: raised 15, missed 26
  words, irrelevant rows raised: 30
  codes: not run: not built yet in 29 bundles; 41 planted rows are assigned to it there
  meaning, mixed_page: raised 9, missed 32
  meaning, different_wording: raised 2, missed 39
  meaning, irrelevant rows raised: 35
  rules: not run: not built yet in 29 bundles; 123 planted rows are assigned to it there
  ai_read: not run: not built yet in 29 bundles; 426 planted rows are assigned to it there
  planted rows no search raised: 216
```

## By topic

```
anticoagulation_monitoring: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: ant-p04; missed 0
    abbreviation: raised 1: ant-p06; missed 0
    old_outside_period: raised 0; missed 1: ant-p08
    family_or_past_history: raised 0; missed 1: ant-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: ant-p09
    different_wording: raised 0; missed 1: ant-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 10 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 4: ant-p09 ant-p10 ant-p11 ant-p12
aortic_aneurysm_dissection: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 1
    relevant_negative: raised 1: aor-p04; missed 0
    abbreviation: raised 1: aor-p06; missed 0
    old_outside_period: raised 0; missed 1: aor-p08
    family_or_past_history: raised 1: aor-p12; missed 0
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: aor-p09
    different_wording: raised 0; missed 1: aor-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: aor-p02 aor-p05 aor-p09 aor-p10 aor-p11
appendicitis: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: app-p04; missed 0
    abbreviation: raised 1: app-p06; missed 0
    old_outside_period: raised 0; missed 1: app-p08
    family_or_past_history: raised 0; missed 1: app-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 1
    mixed_page: raised 1: app-p09; missed 0
    different_wording: raised 0; missed 1: app-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 3: app-p02 app-p10 app-p11
asthma_copd: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 1
    relevant_negative: raised 1: ast-p04; missed 0
    abbreviation: raised 1: ast-p06; missed 0
    old_outside_period: raised 0; missed 1: ast-p08
    family_or_past_history: raised 1: ast-p12; missed 0
    irrelevant rows raised 1: ast-n005
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: ast-p09
    different_wording: raised 0; missed 1: ast-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: ast-p05 ast-p07 ast-p09 ast-p10 ast-p11
cancer_referral: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: can-p04; missed 0
    abbreviation: raised 0; missed 1: can-p06
    old_outside_period: raised 1: can-p08; missed 0
    family_or_past_history: raised 0; missed 1: can-p12
    irrelevant rows raised 2: can-n003 can-n004
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: can-p09
    different_wording: raised 0; missed 1: can-p11
    irrelevant rows raised 2: can-n002 can-n013
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 8: can-p01 can-p03 can-p05 can-p06 can-p07 can-p09 can-p10 can-p11
cauda_equina: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 5
    relevant_negative: raised 3: cau-p10 cau-p11 cau-p12; missed 0
    abbreviation: raised 2: cau-p16 cau-p17; missed 1: cau-p18
    old_outside_period: raised 1: cau-p23; missed 2: cau-p22 cau-p24
    family_or_past_history: raised 1: cau-p34; missed 2: cau-p35 cau-p36
    irrelevant rows raised 1: cau-n029
  codes: not run (not built yet); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 2
    mixed_page: raised 2: cau-p25 cau-p26; missed 1: cau-p27
    different_wording: raised 2: cau-p32 cau-p33; missed 1: cau-p31
    irrelevant rows raised 5: cau-n003 cau-n005 cau-n009 cau-n018 cau-n019
  rules: not run (not built yet); 9 planted rows are assigned to it
  ai_read: not run (not built yet); 30 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 16: cau-p04 cau-p05 cau-p06 cau-p08 cau-p14 cau-p15 cau-p18 cau-p19 cau-p22 cau-p27 cau-p28 cau-p29 cau-p30 cau-p31 cau-p35 cau-p36
cervical_screening: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 3
    relevant_negative: raised 1: cer-p04; missed 0
    abbreviation: raised 0; missed 1: cer-p06
    old_outside_period: raised 0; missed 1: cer-p08
    family_or_past_history: raised 0; missed 1: cer-p12
    irrelevant rows raised 1: cer-n002
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: cer-p09
    different_wording: raised 0; missed 1: cer-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: cer-p06 cer-p07 cer-p09 cer-p10 cer-p11
child_fever_illness: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: chi-p04; missed 0
    abbreviation: raised 1: chi-p06; missed 0
    old_outside_period: raised 0; missed 1: chi-p08
    family_or_past_history: raised 0; missed 1: chi-p12
    irrelevant rows raised 2: chi-n001 chi-n003
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 1
    mixed_page: raised 1: chi-p09; missed 0
    different_wording: raised 0; missed 1: chi-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 6: chi-p03 chi-p05 chi-p07 chi-p10 chi-p11 chi-p12
colorectal_cancer: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 3
    relevant_negative: raised 2: crc-p10 crc-p11; missed 1: crc-p12
    abbreviation: raised 3: crc-p16 crc-p17 crc-p18; missed 0
    old_outside_period: raised 3: crc-p22 crc-p23 crc-p24; missed 0
    family_or_past_history: raised 1: crc-p34; missed 2: crc-p35 crc-p36
    irrelevant rows raised 3: crc-n019 crc-n034 crc-n040
  codes: not run (not built yet); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 4
    mixed_page: raised 2: crc-p25 crc-p27; missed 1: crc-p26
    different_wording: raised 0; missed 3: crc-p31 crc-p32 crc-p33
    irrelevant rows raised 6: crc-n011 crc-n014 crc-n019 crc-n021 crc-n024 crc-n063
  rules: not run (not built yet); 9 planted rows are assigned to it
  ai_read: not run (not built yet); 30 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 11: crc-p04 crc-p06 crc-p19 crc-p26 crc-p28 crc-p29 crc-p30 crc-p31 crc-p32 crc-p33 crc-p36
deep_vein_thrombosis: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 3
    relevant_negative: raised 0; missed 1: dvt-p04
    abbreviation: raised 1: dvt-p06; missed 0
    old_outside_period: raised 0; missed 1: dvt-p08
    family_or_past_history: raised 0; missed 1: dvt-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: dvt-p09
    different_wording: raised 0; missed 1: dvt-p11
    irrelevant rows raised 1: dvt-n006
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 6: dvt-p02 dvt-p04 dvt-p07 dvt-p09 dvt-p10 dvt-p11
depression_anxiety: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 3
    relevant_negative: raised 0; missed 1: dep-p04
    abbreviation: raised 1: dep-p06; missed 0
    old_outside_period: raised 0; missed 1: dep-p08
    family_or_past_history: raised 0; missed 1: dep-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: dep-p09
    different_wording: raised 0; missed 1: dep-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 8: dep-p04 dep-p05 dep-p07 dep-p08 dep-p09 dep-p10 dep-p11 dep-p12
diabetes: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 0
    relevant_negative: raised 1: dia-p04; missed 0
    abbreviation: raised 1: dia-p06; missed 0
    old_outside_period: raised 1: dia-p08; missed 0
    family_or_past_history: raised 1: dia-p12; missed 0
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: dia-p09
    different_wording: raised 0; missed 1: dia-p11
    irrelevant rows raised 3: dia-n012 dia-n015 dia-n018
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: dia-p03 dia-p07 dia-p09 dia-p10 dia-p11
ectopic_pregnancy: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: ect-p04; missed 0
    abbreviation: raised 1: ect-p06; missed 0
    old_outside_period: raised 0; missed 1: ect-p08
    family_or_past_history: raised 0; missed 1: ect-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: ect-p09
    different_wording: raised 0; missed 1: ect-p11
    irrelevant rows raised 1: ect-n006
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: ect-p03 ect-p07 ect-p09 ect-p10 ect-p11
endometriosis: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: end-p04; missed 0
    abbreviation: raised 0; missed 1: end-p06
    old_outside_period: raised 0; missed 1: end-p08
    family_or_past_history: raised 1: end-p12; missed 0
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: end-p09
    different_wording: raised 0; missed 1: end-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 6: end-p01 end-p02 end-p07 end-p09 end-p10 end-p11
epilepsy_seizure: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 0; missed 1: epi-p04
    abbreviation: raised 1: epi-p06; missed 0
    old_outside_period: raised 1: epi-p08; missed 0
    family_or_past_history: raised 0; missed 1: epi-p12
    irrelevant rows raised 1: epi-n004
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: epi-p09
    different_wording: raised 0; missed 1: epi-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: epi-p04 epi-p07 epi-p09 epi-p10 epi-p11
heart_failure: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: hea-p04; missed 0
    abbreviation: raised 1: hea-p06; missed 0
    old_outside_period: raised 0; missed 1: hea-p08
    family_or_past_history: raised 0; missed 1: hea-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: hea-p09
    different_wording: raised 0; missed 1: hea-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: hea-p05 hea-p09 hea-p10 hea-p11 hea-p12
hypertension: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 1
    relevant_negative: raised 1: hyp-p04; missed 0
    abbreviation: raised 1: hyp-p06; missed 0
    old_outside_period: raised 0; missed 1: hyp-p08
    family_or_past_history: raised 1: hyp-p12; missed 0
    irrelevant rows raised 2: hyp-n001 hyp-n007
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: hyp-p09
    different_wording: raised 0; missed 1: hyp-p11
    irrelevant rows raised 1: hyp-n001
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: hyp-p01 hyp-p08 hyp-p09 hyp-p10 hyp-p11
ischaemic_heart_disease: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 3
    relevant_negative: raised 3: ihd-p10 ihd-p11 ihd-p12; missed 0
    abbreviation: raised 3: ihd-p16 ihd-p17 ihd-p18; missed 0
    old_outside_period: raised 1: ihd-p23; missed 2: ihd-p22 ihd-p24
    family_or_past_history: raised 2: ihd-p35 ihd-p36; missed 1: ihd-p34
    irrelevant rows raised 2: ihd-n010 ihd-n011
  codes: not run (not built yet); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 6
    mixed_page: raised 0; missed 3: ihd-p25 ihd-p26 ihd-p27
    different_wording: raised 0; missed 3: ihd-p31 ihd-p32 ihd-p33
    irrelevant rows raised 1: ihd-n003
  rules: not run (not built yet); 9 planted rows are assigned to it
  ai_read: not run (not built yet); 29 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 13: ihd-p04 ihd-p05 ihd-p14 ihd-p15 ihd-p25 ihd-p26 ihd-p27 ihd-p28 ihd-p29 ihd-p30 ihd-p31 ihd-p32 ihd-p33
meningitis: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 0
    relevant_negative: raised 1: men-p04; missed 0
    abbreviation: raised 1: men-p06; missed 0
    old_outside_period: raised 1: men-p08; missed 0
    family_or_past_history: raised 1: men-p12; missed 0
    irrelevant rows raised 1: men-n002
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: men-p09
    different_wording: raised 0; missed 1: men-p11
    irrelevant rows raised 2: men-n002 men-n012
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: men-p02 men-p07 men-p09 men-p10 men-p11
opiate_dependence: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 4
    relevant_negative: raised 2: opi-p10 opi-p12; missed 1: opi-p11
    abbreviation: raised 2: opi-p16 opi-p17; missed 1: opi-p18
    old_outside_period: raised 2: opi-p22 opi-p23; missed 1: opi-p24
    family_or_past_history: raised 2: opi-p34 opi-p36; missed 1: opi-p35
    irrelevant rows raised 1: opi-n010
  codes: not run (not built yet); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 6
    mixed_page: raised 0; missed 3: opi-p25 opi-p26 opi-p27
    different_wording: raised 0; missed 3: opi-p31 opi-p32 opi-p33
    irrelevant rows raised 0
  rules: not run (not built yet); 9 planted rows are assigned to it
  ai_read: not run (not built yet); 29 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 15: opi-p02 opi-p04 opi-p11 opi-p18 opi-p19 opi-p24 opi-p25 opi-p26 opi-p27 opi-p28 opi-p29 opi-p30 opi-p31 opi-p32 opi-p33
osteoporosis_fracture: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: ost-p04; missed 0
    abbreviation: raised 1: ost-p06; missed 0
    old_outside_period: raised 0; missed 1: ost-p08
    family_or_past_history: raised 0; missed 1: ost-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: ost-p09
    different_wording: raised 0; missed 1: ost-p11
    irrelevant rows raised 1: ost-n006
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 6: ost-p07 ost-p08 ost-p09 ost-p10 ost-p11 ost-p12
pre_eclampsia: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 1
    relevant_negative: raised 1: pre-p04; missed 0
    abbreviation: raised 1: pre-p06; missed 0
    old_outside_period: raised 1: pre-p08; missed 0
    family_or_past_history: raised 0; missed 1: pre-p12
    irrelevant rows raised 2: pre-n001 pre-n003
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: pre-p09
    different_wording: raised 0; missed 1: pre-p11
    irrelevant rows raised 1: pre-n001
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 4: pre-p09 pre-p10 pre-p11 pre-p12
pulmonary_embolism: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 6
    relevant_negative: raised 3: pul-p10 pul-p11 pul-p12; missed 0
    abbreviation: raised 2: pul-p16 pul-p17; missed 1: pul-p18
    old_outside_period: raised 0; missed 3: pul-p22 pul-p23 pul-p24
    family_or_past_history: raised 1: pul-p36; missed 2: pul-p34 pul-p35
    irrelevant rows raised 2: pul-n001 pul-n002
  codes: not run (not built yet); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 6
    mixed_page: raised 0; missed 3: pul-p25 pul-p26 pul-p27
    different_wording: raised 0; missed 3: pul-p31 pul-p32 pul-p33
    irrelevant rows raised 1: pul-n024
  rules: not run (not built yet); 9 planted rows are assigned to it
  ai_read: not run (not built yet); 30 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 18: pul-p03 pul-p04 pul-p05 pul-p06 pul-p08 pul-p15 pul-p18 pul-p19 pul-p24 pul-p25 pul-p26 pul-p27 pul-p28 pul-p29 pul-p30 pul-p31 pul-p32 pul-p33
safeguarding: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 3
    relevant_negative: raised 0; missed 1: saf-p04
    abbreviation: raised 1: saf-p06; missed 0
    old_outside_period: raised 0; missed 1: saf-p08
    family_or_past_history: raised 0; missed 1: saf-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: saf-p09
    different_wording: raised 0; missed 1: saf-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 9: saf-p01 saf-p02 saf-p04 saf-p07 saf-p08 saf-p09 saf-p10 saf-p11 saf-p12
sepsis: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 6
    relevant_negative: raised 1: sep-p10; missed 2: sep-p11 sep-p12
    abbreviation: raised 2: sep-p16 sep-p17; missed 1: sep-p18
    old_outside_period: raised 2: sep-p22 sep-p23; missed 1: sep-p24
    family_or_past_history: raised 1: sep-p36; missed 2: sep-p34 sep-p35
    irrelevant rows raised 4: sep-n001 sep-n002 sep-n048 sep-n123
  codes: not run (not built yet); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 5
    mixed_page: raised 1: sep-p25; missed 2: sep-p26 sep-p27
    different_wording: raised 0; missed 3: sep-p31 sep-p32 sep-p33
    irrelevant rows raised 8: sep-n009 sep-n016 sep-n020 sep-n032 sep-n048 sep-n091 sep-n110 sep-n128
  rules: not run (not built yet); 9 planted rows are assigned to it
  ai_read: not run (not built yet); 27 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 17: sep-p05 sep-p06 sep-p07 sep-p11 sep-p13 sep-p14 sep-p18 sep-p19 sep-p26 sep-p27 sep-p28 sep-p29 sep-p30 sep-p31 sep-p32 sep-p33 sep-p34
stroke_tia: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 0; missed 1: str-p04
    abbreviation: raised 1: str-p06; missed 0
    old_outside_period: raised 0; missed 1: str-p08
    family_or_past_history: raised 1: str-p12; missed 0
    irrelevant rows raised 4: str-n001 str-n002 str-n003 str-n007
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 1
    mixed_page: raised 1: str-p09; missed 0
    different_wording: raised 0; missed 1: str-p11
    irrelevant rows raised 1: str-n002
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: str-p05 str-p07 str-p08 str-p10 str-p11
suicide_risk: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: sui-p04; missed 0
    abbreviation: raised 1: sui-p06; missed 0
    old_outside_period: raised 0; missed 1: sui-p08
    family_or_past_history: raised 0; missed 1: sui-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: sui-p09
    different_wording: raised 0; missed 1: sui-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 8: sui-p02 sui-p03 sui-p07 sui-p08 sui-p09 sui-p10 sui-p11 sui-p12
testicular_torsion: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 3
    relevant_negative: raised 0; missed 1: tor-p04
    abbreviation: raised 1: tor-p06; missed 0
    old_outside_period: raised 0; missed 1: tor-p08
    family_or_past_history: raised 0; missed 1: tor-p12
    irrelevant rows raised 0
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 1
    mixed_page: raised 1: tor-p09; missed 0
    different_wording: raised 0; missed 1: tor-p11
    irrelevant rows raised 1: tor-n003
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 11 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 5: tor-p04 tor-p08 tor-p10 tor-p11 tor-p12
thyroid_disease: 12 planted rows, 20 irrelevant rows
  words: ran; planted rows assigned 4, missed 2
    relevant_negative: raised 1: thy-p04; missed 0
    abbreviation: raised 1: thy-p06; missed 0
    old_outside_period: raised 0; missed 1: thy-p08
    family_or_past_history: raised 0; missed 1: thy-p12
    irrelevant rows raised 1: thy-n006
  codes: not run (not built yet); 1 planted rows are assigned to it
  meaning: ran; planted rows assigned 2, missed 2
    mixed_page: raised 0; missed 1: thy-p09
    different_wording: raised 0; missed 1: thy-p11
    irrelevant rows raised 0
  rules: not run (not built yet); 3 planted rows are assigned to it
  ai_read: not run (not built yet); 10 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 3: thy-p09 thy-p10 thy-p11
```

## With codes, meaning and rules

What `make eval-focus` printed on 2026-12-23 with the codes search, the meaning search per entry and the rules search built. The AI read was not built. No pack word, question or rule was changed to suit a row. Planted rows no search raises: 135, against 216 above and 237 before the two triggers were corrected.

- **Meaning** is now the search per entry, not the whole-page search of the first section. It raises a fixed number of the closest entries to each question, so in a bundle this small it also raises many ordinary rows: 309 against 35. A real case has thousands of entries and the same fixed number.
- **Only `colorectal_cancer` has short questions and rules in the pack.** For every other topic the meaning search asks only the issue's own words, and the rules search has nothing to look for.
- **Codes** ran nowhere: the launch pack has no licensed code list. Its 41 rows wait for one.
- **Rules** worked from the words alone, because the rows have no extracted facts. This says nothing about comparing a result with its printed range; the unit tests do. With no fact to compare, any row that names a rule's test is raised, which is most of the ordinary rows it raised.
- The rules search missed `crc-p05`, `crc-p06` and `crc-p09`: none contains a word of the pack's rules. No other search raised `crc-p05` or `crc-p06`.

```
all 29 bundles
  words, relevant_negative: raised 31, missed 10
  words, abbreviation: raised 34, missed 7
  words, old_outside_period: raised 14, missed 27
  words, family_or_past_history: raised 15, missed 26
  words, irrelevant rows raised: 30
  codes: not run: the pack has no code list for the topic in 29 bundles; 41 planted rows are assigned to it there
  meaning, mixed_page: raised 22, missed 19
  meaning, different_wording: raised 13, missed 28
  meaning, irrelevant rows raised: 309
  rules: not run: the pack has no rules for the topic in 28 bundles; 114 planted rows are assigned to it there
  rules, abnormal_result_no_comment: raised 3, missed 0
  rules, drug_implies_issue: raised 1, missed 2
  rules, missed_appointment: raised 2, missed 1
  rules, irrelevant rows raised: 10
  ai_read: not run: not built yet in 29 bundles; 426 planted rows are assigned to it there
  planted rows no search raised: 135
```

### colorectal_cancer, the one topic with all its data

```
colorectal_cancer: 36 planted rows, 154 irrelevant rows
  words: ran; planted rows assigned 12, missed 3
    relevant_negative: raised 2: crc-p10 crc-p11; missed 1: crc-p12
    abbreviation: raised 3: crc-p16 crc-p17 crc-p18; missed 0
    old_outside_period: raised 3: crc-p22 crc-p23 crc-p24; missed 0
    family_or_past_history: raised 1: crc-p34; missed 2: crc-p35 crc-p36
    irrelevant rows raised 3: crc-n019 crc-n034 crc-n040
  codes: not run (the pack has no code list for the topic); 3 planted rows are assigned to it
  meaning: ran; planted rows assigned 6, missed 2
    mixed_page: raised 3: crc-p25 crc-p26 crc-p27; missed 0
    different_wording: raised 1: crc-p31; missed 2: crc-p32 crc-p33
    irrelevant rows raised 36: crc-n008 crc-n009 crc-n010 crc-n011 crc-n012 crc-n018 crc-n019 crc-n020 crc-n021 crc-n022 crc-n023 crc-n024 crc-n025 crc-n026 crc-n028 crc-n029 crc-n033 crc-n034 crc-n035 crc-n036 crc-n038 crc-n048 crc-n052 crc-n059 crc-n063 crc-n069 crc-n070 crc-n082 crc-n095 crc-n100 crc-n101 crc-n107 crc-n128 crc-n137 crc-n143 crc-n152
  rules: ran; planted rows assigned 9, missed 3
    abnormal_result_no_comment: raised 3: crc-p01 crc-p02 crc-p03; missed 0
    drug_implies_issue: raised 1: crc-p04; missed 2: crc-p05 crc-p06
    missed_appointment: raised 2: crc-p07 crc-p08; missed 1: crc-p09
    irrelevant rows raised 10: crc-n001 crc-n002 crc-n003 crc-n004 crc-n005 crc-n006 crc-n007 crc-n026 crc-n027 crc-n128
  ai_read: not run (not built yet); 30 planted rows are assigned to it
  planted rows no search raised (core and unreadable left out) 9: crc-p05 crc-p06 crc-p19 crc-p28 crc-p29 crc-p30 crc-p32 crc-p33 crc-p36
```

### Planted rows no search raised, by topic

```
anticoagulation_monitoring 2: ant-p10 ant-p11
aortic_aneurysm_dissection 2: aor-p10 aor-p11
appendicitis 1: app-p11
asthma_copd 2: ast-p09 ast-p10
cancer_referral 1: can-p10
cauda_equina 18: cau-p02 cau-p03 cau-p04 cau-p05 cau-p06 cau-p14 cau-p15 cau-p18 cau-p19 cau-p22 cau-p24 cau-p27 cau-p28 cau-p29 cau-p30 cau-p31 cau-p33 cau-p36
cervical_screening 2: cer-p06 cer-p10
child_fever_illness 2: chi-p10 chi-p11
colorectal_cancer 9: crc-p05 crc-p06 crc-p19 crc-p28 crc-p29 crc-p30 crc-p32 crc-p33 crc-p36
deep_vein_thrombosis 2: dvt-p07 dvt-p11
depression_anxiety 2: dep-p04 dep-p11
diabetes 3: dia-p07 dia-p10 dia-p11
ectopic_pregnancy 2: ect-p07 ect-p10
endometriosis 4: end-p01 end-p02 end-p07 end-p10
epilepsy_seizure 2: epi-p09 epi-p10
heart_failure 3: hea-p05 hea-p09 hea-p11
hypertension 3: hyp-p01 hyp-p10 hyp-p11
ischaemic_heart_disease 10: ihd-p04 ihd-p05 ihd-p14 ihd-p25 ihd-p26 ihd-p27 ihd-p28 ihd-p30 ihd-p31 ihd-p32
meningitis 3: men-p07 men-p09 men-p11
opiate_dependence 12: opi-p02 opi-p04 opi-p18 opi-p19 opi-p24 opi-p25 opi-p27 opi-p28 opi-p29 opi-p30 opi-p31 opi-p33
osteoporosis_fracture 2: ost-p09 ost-p10
pre_eclampsia 1: pre-p10
pulmonary_embolism 16: pul-p03 pul-p04 pul-p05 pul-p06 pul-p13 pul-p18 pul-p19 pul-p24 pul-p25 pul-p27 pul-p28 pul-p29 pul-p30 pul-p31 pul-p32 pul-p33
safeguarding 4: saf-p04 saf-p09 saf-p10 saf-p11
sepsis 16: sep-p05 sep-p06 sep-p13 sep-p14 sep-p18 sep-p19 sep-p25 sep-p26 sep-p27 sep-p28 sep-p29 sep-p30 sep-p31 sep-p32 sep-p33 sep-p34
stroke_tia 2: str-p10 str-p11
suicide_risk 3: sui-p03 sui-p09 sui-p10
testicular_torsion 3: tor-p08 tor-p10 tor-p11
thyroid_disease 3: thy-p09 thy-p10 thy-p11
```
