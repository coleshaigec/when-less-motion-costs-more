"""Offline reconstruction and compact exploratory Experiment 1 exhibits."""

from __future__ import annotations

import argparse
import csv
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from hashlib import sha256
from math import hypot
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
import pyarrow.compute as pc
import pyarrow.parquet as pq
from shapely import from_wkb, unary_union
from shapely.geometry import LineString, Point

from autonomy_at_scale.pedestrian_trips import DEFAULT_TIMETABLE, Regime
from autonomy_at_scale.production_economics import Economics


def read(directory, name):
    return pq.read_table(directory / f"{name}.parquet")


def history(events, time):
    """Right-continuous count and exact count-time area on a closed observation window."""
    count = 0
    area = 0.0
    previous = 0.0
    for epoch, delta in sorted(events):
        if epoch > time:
            break
        area += count * (epoch - previous)
        count += delta
        previous = epoch
    return count, area + count * (time - previous)


def duration(intervals, start, end):
    return sum(max(0.0, min(b, end) - max(a, start)) for a, b in intervals)


def reconstruct(row):
    directory = Path(row["output"])
    production = read(directory, "production").to_pylist()
    execution = read(directory, "execution").to_pylist()
    workforce = read(directory, "workforce").to_pylist()
    trajectories = read(directory, "trajectories").to_pylist()
    terminal = row["result"]
    horizon = terminal["time"]
    outcome = Counter(p["outcome"] for p in production)
    releases = {p["job"]: p for p in production if p["outcome"] == "release"}
    completed = {p["job"]: p["time"] for p in production if p["outcome"] == "completion"}
    revisions = defaultdict(list)
    job_events, request_events = [], []
    processing, queues = defaultdict(list), defaultdict(list)
    loaded = defaultdict(list)
    handling = defaultdict(list)
    handling_started = {}
    pickup = {}
    previous = {}
    stations = {p["station"] for p in production if p["station"] is not None}
    for p in production:
        t, event, job, step = (p[k] for k in ("time", "outcome", "job", "step"))
        if event in ("release", "completion"):
            job_events.append((t, 1 if event == "release" else -1))
        if event in ("request", "dropoff_complete"):
            request_events.append((t, 1 if event == "request" else -1))
        if event == "deadline_revised":
            revisions[job].append((t, p["deadline"]))
        if event in ("pickup_start", "dropoff_start"):
            handling_started[p["robot"]] = t
        if event in ("pickup_complete", "dropoff_complete"):
            handling[p["robot"]].append((handling_started.pop(p["robot"]), t))
        if event in ("processing_complete", "dropoff_complete"):
            previous[job, step] = t
        if event == "processing_start":
            processing[p["station"]].append((t, min(horizon, t + p["detail"])))
            queues[p["station"]].append((t - p["queue_wait"], t))
        if event == "unfinished" and p["station"] is not None:
            ready = previous.get((job, step - 1), releases[job]["time"])
            if not any(x["job"] == job and x["step"] == step
                       and x["outcome"] == "processing_start" for x in production):
                queues[p["station"]].append((ready, horizon))
        if event == "pickup_complete":
            pickup[p["request"]] = (t,p["robot"])
        if event == "dropoff_complete":
            start,r = pickup.pop(p["request"])
            loaded[r].append((start,t))
    for start,r in pickup.values():
        loaded[r].append((start,horizon))
    for r,start in handling_started.items():
        handling[r].append((start,horizon))
    motion = [(p["t_start"],p["t_end"],hypot(p["vx"],p["vy"]),p["entity_id"])
              for p in trajectories if p["entity_kind"]==0 and hypot(p["vx"],p["vy"])]
    economy = Economics(**terminal["configuration"]["economics"])
    speed_changes = defaultdict(float)
    for a,b,v,_ in motion:
        speed_changes[a] += v
        speed_changes[b] -= v
    distance_times, distances, speeds = [0.], [0.], [0.]
    for epoch, change in sorted(speed_changes.items()):
        distance_times.append(epoch)
        distances.append(distances[-1] + speeds[-1] * (epoch-distance_times[-2]))
        speeds.append(speeds[-1] + change)
    geometry = json.loads((directory/"facility.json").read_text())["facility"]
    crosses = unary_union([from_wkb(bytes.fromhex(c["region"]["wkb_le_hex"])) for c in geometry["crossings"]])
    crossing_exposure = 0.
    for state in trajectories:
        if state["entity_kind"] != 1:
            continue
        length = hypot(state["vx"], state["vy"])
        interval = state["t_end"] - state["t_start"]
        a = state["x0"], state["y0"]
        if length and interval:
            b = a[0]+interval*state["vx"], a[1]+interval*state["vy"]
            crossing_exposure += crosses.intersection(LineString((a,b))).length / length
        elif crosses.covers(Point(a)):
            crossing_exposure += interval

    def accrued(epoch):
        holding = late = distance = 0.
        for job,p in releases.items():
            begin, end = p["time"], min(epoch, completed.get(job,horizon))
            if end <= begin:
                continue
            holding += (end-begin)*p["holding_rate"]
            cursor, deadline = begin, p["original_deadline"]
            for t, d in [*revisions[job], (end, deadline)]:
                stop = min(t, end)
                late += economy.lateness_between(
                    p["lateness_weight"], max(cursor-deadline,0), max(stop-deadline,0)
                )
                if stop == end:
                    break
                cursor,deadline = stop,d
        i=bisect_right(distance_times,epoch)-1
        distance=distances[i]+speeds[i]*(epoch-distance_times[i])
        return holding,late,economy.eta*distance

    n,area=history(job_events,horizon)
    outstanding,request_area=history(request_events,horizon)
    assert n == terminal["terminal_wip"] and outstanding == terminal["terminal_transport"]
    expected = terminal["costs"]
    assert all(abs(x-expected[k])<1e-6 for x,k in zip(accrued(horizon),("holding","lateness","motion")))
    epochs=sorted(set([*range(0,int(horizon),60),horizon,
                      *(t for a,b,_ in DEFAULT_TIMETABLE for t in (a,b) if t<=horizon)]))
    workforce_times=[p["time"] for p in workforce]
    series=[]
    for t in epochs:
        h,l,m=accrued(t)
        series.append(dict(time=t,wip=history(job_events,t)[0],backlog=history(request_events,t)[0],
                           active_pedestrians=workforce[bisect_right(workforce_times,t)-1]["active"],
                           holding=h,lateness=l,motion=m))
    moving = sum(b-a for a,b,_,_ in motion)
    loaded_moving=sum(duration(loaded[r],a,b) for a,b,_,r in motion)
    fleet=terminal["fleet"]
    runtime=row["runtime_seconds"]
    windows=[]
    for begin,end,phase in DEFAULT_TIMETABLE:
        if phase not in (Regime.COFFEE_OUT,Regime.LUNCH_OUT,Regime.RETURN) or end>horizon:
            continue
        recovery=min(horizon,end+600)
        windows.append(dict(start=begin,end=end,recovery=recovery,phase=phase.value,
            wip=[history(job_events,t)[0] for t in (begin,end,recovery)],
            backlog=[history(request_events,t)[0] for t in (begin,end,recovery)],
            pedestrian_stops=sum(begin<=p["time"]<end and p["outcome"]=="stopped"
                                 and p["reason"]=="pedestrian" for p in execution)))
    return {
        "run_id":row["run_id"],"architecture":row["spec"]["architecture"],
        "replication":row["spec"]["replication"],"multiplier":row["spec"]["condition"]["arrival_multiplier"],
        "external_arrivals":outcome["release"]-terminal["initial_wip"],"completed":outcome["completion"],
        "initial_wip":terminal["initial_wip"],"terminal_wip":n,"mean_wip":area/horizon,
        "transport_released":outcome["request"]-terminal["initial_transport"],
        "transport_completed":outcome["dropoff_complete"],"terminal_transport":outstanding,
        "mean_transport":request_area/horizon,
        "processing_s":sum(duration(v,0,horizon) for v in processing.values()),
        "mean_station_queue":sum(duration(v,0,horizon) for v in queues.values())/horizon,
        "stations":{s:dict(processing_s=duration(processing[s],0,horizon),
                           nonprocessing_s=horizon-duration(processing[s],0,horizon),
                           queue_order_s=duration(queues[s],0,horizon)) for s in sorted(stations)},
        "loaded_moving_s":loaded_moving,"unloaded_moving_s":moving-loaded_moving,
        "handling_s":sum(duration(v,0,horizon) for v in handling.values()),
        "blocked_s":sum(fleet["blocked_seconds"].values()),"pedestrian_wait_s":fleet["pedestrian_wait"],
        "pedestrian_stops":fleet["stops"],"pedestrian_trips":sum(p["observation"]=="initiation" for p in workforce),
        "persistent_cycles":fleet["deadlocks"],"protective_episodes":sum(
            terminal["diagnostics"][k] for k in ("robot_robot_contact_episodes","robot_pedestrian_contact_episodes")),
        "resource_denials":sum(p["outcome"]=="denied" for p in execution),
        "holding":expected["holding"],"lateness":expected["lateness"],"motion":expected["motion"],
        "total":sum(expected.values()),"runtime_s":runtime,
        "optimizer_s":terminal["optimizer"].get("optimizer_ns",0)/1e9,
        "optimizer_calls":terminal["optimizer"].get("calls",0),
        "events":terminal["des"]["valid_events_processed"],
        "rss_native":terminal["peak_rss_platform_units"],"artifact_bytes":terminal["artifact_bytes"],
        "series":series,"disturbance_windows":windows,"pedestrian_crossing_exposure_s":crossing_exposure,
    }


def pairing(batch):
    groups=defaultdict(list)
    for row in batch["runs"]:
        spec=row["spec"]
        key=json.dumps([spec["condition"],spec["replication"]],sort_keys=True)
        if row["status"]=="complete":
            groups[key].append(Path(row["output"]))
    results=[]
    for key,paths in sorted(groups.items()):
        if len(paths)!=2:
            continue
        a,b=[read(p,"production") for p in paths]
        releases=[t.filter(pc.equal(t["outcome"],"release")).select(
            ["job","time","deadline","original_deadline","holding_rate","lateness_weight","origin","destination","station"]
        ) for t in (a,b)]
        services=[{(p["job"],p["step"],p["outcome"]):p["detail"]
                   for p in t.to_pylist() if p["outcome"] in ("processing_start","pickup_start","dropoff_start")}
                  for t in (a,b)]
        shared=services[0].keys() & services[1].keys()
        ped=[read(p,"trajectories") for p in paths]
        ped=[t.filter(pc.equal(t["entity_kind"],1)) for t in ped]
        own=[read(p,"workforce") for p in paths]
        assert releases[0].equals(releases[1]) and ped[0].equals(ped[1]) and own[0].equals(own[1])
        assert all(services[0][j]==services[1][j] for j in shared)
        results.append(dict(key=json.loads(key),release_count=releases[0].num_rows,
            release_hash=sha256(json.dumps(releases[0].to_pylist(),sort_keys=True).encode()).hexdigest(),
            service_starts_each=[len(t) for t in services],shared_services=len(shared),
            workforce_rows=own[0].num_rows,pedestrian_trajectory_rows=ped[0].num_rows,exact=True))
    return results


def render(rows, pairs, output):
    plt.style.use("seaborn-v0_8-whitegrid")
    colors={"centralized":"#14656b","decentralized":"#9d492f"}
    for name,title,ylabel,keys in [
        ("production","Production demand and completions","Orders per workday",("external_arrivals","completed")),
        ("workstation","Workstation processing and queues","Minutes or time-average count",("processing_s","mean_station_queue")),
        ("robots","Robot motion and resource blocking","Robot-minutes",("loaded_moving_s","unloaded_moving_s","blocked_s")),
        ("pedestrian","Pedestrian activity and robot interruptions","Trips, stops or wait seconds",("pedestrian_trips","pedestrian_stops","pedestrian_wait_s")),
        ("economic","Accrued economic components","Cost units",("holding","lateness","motion")),
        ("runtime","Execution and planner runtime","Host seconds",("runtime_s","optimizer_s")),
    ]:
        fig,axes=plt.subplots(1,len(keys),figsize=(4.3*len(keys),4),squeeze=False)
        for ax,k in zip(axes[0],keys,strict=True):
            for r in rows:
                y=r[k]/60 if k in ("processing_s","loaded_moving_s","unloaded_moving_s","blocked_s") else r[k]
                label=f'{r["architecture"][0].upper()}, r{r["replication"]}'
                ax.scatter(r["multiplier"]+(.025 if r["architecture"]=="decentralized" else -.025),y,
                           c=colors[r["architecture"]],marker="o" if r["replication"]==0 else "^",label=label,alpha=.78)
            units = {"mean_station_queue":"Mean queued orders", "processing_s":"Station-minutes",
                     "pedestrian_trips":"Trips", "pedestrian_stops":"Stops", "pedestrian_wait_s":"Robot-seconds"}
            ax.set(xlabel="Arrival intensity multiplier",ylabel=units.get(k,ylabel),
                   title=k.replace("_"," ").capitalize())
        fig.suptitle(title)
        handles, labels=axes[0,0].get_legend_handles_labels()
        legend=dict(zip(labels,handles))
        fig.legend(legend.values(),legend.keys(),loc="lower center",ncol=4)
        fig.tight_layout(rect=(0,.09,1,.93))
        fig.savefig(output/f"{name}.png",dpi=150)
        plt.close(fig)
    for key,title in (("wip","Production WIP"),("backlog","Outstanding transports")):
        alphas=sorted({r["multiplier"] for r in rows})
        fig,axes=plt.subplots(len(alphas),1,sharex=True,figsize=(11,2.3*len(alphas)),squeeze=False)
        for ax,a in zip(axes[:,0],alphas,strict=True):
            for start,end,regime in DEFAULT_TIMETABLE:
                if regime in (Regime.COFFEE_OUT,Regime.LUNCH_OUT,Regime.RETURN):
                    ax.axvspan(start/3600,end/3600,color="#eab464",alpha=.25)
            for r in rows:
                if r["multiplier"]==a:
                    ax.step([p["time"]/3600 for p in r["series"]],[p[key] for p in r["series"]],where="post",
                            c=colors[r["architecture"]],linestyle="-" if r["replication"]==0 else "--",alpha=.76)
            ax.set_ylabel(f"α {a:g}\nCount")
        axes[-1,0].set(xlabel="Simulated hours")
        fig.suptitle(f"{title} · shaded scheduled outbound and return surges")
        handles=[Line2D([],[],color=color,label=label) for label,color in
                 (("Centralized",colors["centralized"]),("Decentralized",colors["decentralized"]))]
        handles.extend(Line2D([],[],color="#444444",ls=style,label=f"Replication {i}")
                       for i,style in enumerate(("-","--")))
        fig.legend(handles=handles,loc="lower center",ncol=4)
        fig.tight_layout(rect=(0,.035,1,.96))
        fig.savefig(output/f"{key}.png",dpi=150)
        plt.close(fig)
    fig,ax=plt.subplots(figsize=(8,4))
    for r in pairs:
        ax.scatter(r["spec"]["condition"]["arrival_multiplier"],r["difference"],
                   marker="o" if r["replication"]==0 else "^",color="#14656b")
    ax.axhline(0,c="#777777",lw=1)
    ax.set(xlabel="Arrival intensity multiplier",ylabel="D − C accrued cost",title="Individual paired differences")
    ax.legend(handles=[Line2D([],[],color="#14656b",marker=m,ls="none",label=f"Replication {i}")
                       for i,m in enumerate(("o","^"))])
    fig.tight_layout()
    fig.savefig(output/"paired.png",dpi=150)
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    batch=json.loads(args.batch.read_text())
    args.output.mkdir(parents=True,exist_ok=True)
    rows=[reconstruct(r) for r in batch["runs"] if r["status"]=="complete"]
    result={"metrics":rows,"pairing":pairing(batch),
            "excluded":[{k:r.get(k) for k in ("run_id","status","error","output")} for r in batch["runs"] if r["status"]!="complete"]}
    (args.output/"metrics.json").write_text(json.dumps(result,indent=2)+"\n")
    compact=[{k:v for k,v in row.items() if k not in ("series","stations","disturbance_windows")} for row in rows]
    if compact:
        with (args.output/"runs.csv").open("w",newline="") as file:
            writer=csv.DictWriter(file,list(compact[0]))
            writer.writeheader()
            writer.writerows(compact)
        render(rows,batch["pairs"],args.output)


if __name__=="__main__":
    main()
