"""The revenue swarm: learns from how the owner's own posted Shorts perform and feeds the winners back.

  data.py        Collector   performance numbers (from Metricool) joined to each Short's script and features
  rank.py        Ranker      scores videos: revenue and revenue per 1,000 views once there is enough revenue,
                             until then views, watch time and full-watch rate
  patterns.py    Analyst     what the top videos share that the rest don't (hook, title, length, shots, time)
  knowledge.py   Keeper      the shared knowledge base: rules with evidence that strengthen when they keep
                             winning and retire when they stop; brief() is what every writing agent reads
  strategist.py  Strategist  queues new Shorts built on the winners (up to a daily limit)
  agent.py       SwarmAgent  runs the cycle on the dashboard's tick whenever new numbers arrive

    python -m agentwhip.swarm save <metricool.json>    store fresh numbers (the daily scheduled task does this)
    python -m agentwhip.swarm cycle                    run Collector -> Ranker -> Analyst -> Keeper now
    python -m agentwhip.swarm brief                    print what the writers are told
Settings: swarm.toml.
"""
