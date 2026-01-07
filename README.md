# Power consumption tracking for network protocols

this project tracks power consumption for different long-running network protocols. 

## protocols

- BASE (no protocol, app is not open, regular phone os activity)
- UDP
- TCP
- QUIC

## running the scripts

### generating a trace
- connect the device, run the command, and follow prompts
`./perfetto.sh`


### retrieving data from traces
`python3 analyze.py --traces_dir PATH_TO_TRACES_DIR --out_csv PATH_TO_OUTPUT_CSV`

### generating plots

this command is to run the full-set script with csvs generated from the previous step named "1_second.csv" "30_second.csv" and "60_second.csv"

`python3 plot_protocol_power_intervals.py   --csv_1s 1_second.csv   --csv_30s 30_second.csv   --csv_60s 60_second.csv   --out_dir PATH_TO_OUTPUT_DIRECTORY   --fmt png   --err std`

output format options:
`--fmt {png, pdf}`

error options:
`--err {std, sem}`

## metrics

best metric for energy: mwh (milliwatt-hours) - calculated by taking time integral of power. used a trapezoidal integral.

drain_mah (milliamp-hours) - battery drain over 1 hour, calculated as difference between initial and final battery charge - how much charge did the battery lose? The battery did not lose that much charge over 1 hour so there is not much difference between network protocols. 1 mah = 1 milliamp drawn over 1 hour. 

## plots

mean value + 1 standard deviation error bar. 

## high power for base?

baseline (no protocol) seems to actually consume more energy than running some protocol...

some thoughts (with help from chatgpt)

- statistical differences. the difference is very small and can simply be accounted to randomness/noise.

- when no persistent network connection exists for some app the cellular device may be in a "tail state" where it sporadically checks for connectivity. this may consume more power than simple, low-energy, stable network activity?

- same logic, but for CPU? stable, low-energy cpu work may be better than wake-up/cold-starts to check for activity? This does not make as much sense. 

- when a protocol is running the app stays in the foreground and so requires less OS scheduling work? 

## notes

for all protocols, packets are sent and received at {1, 30, 60} second intervals, no intermittent connects/disconnects. 

each trace is conducted over 1 hour (automatically terminated via timer).

5 1-hour traces were captured for each protocol.

screen is turned off (phone put to "sleep" by clicking power button once).


