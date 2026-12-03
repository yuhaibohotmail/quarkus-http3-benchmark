import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter


ROOT = Path(__file__).resolve().parent
COLORS = {'Go':'#505965', 'Reactive Routes':'#5C75A3', 'REST worker pool':'#A45624',
          'REST Uni':'#147D72', 'REST VT':'#77558B'}
SHAPES = (('fast',128,1,'1 KiB immediate · 128 × 1'), ('fast',64,8,'1 KiB immediate · 64 × 8'),
          ('wait20',512,1,'20 ms wait · 512 × 1'))


def style(ax):
    ax.set_facecolor('#F1F5FA')
    ax.grid(axis='y', color='#D9E2EC', linewidth=.75)
    ax.tick_params(length=0, colors='#243E58', labelsize=9)
    for spine in ax.spines.values():
        spine.set_visible(False)


def draw(data, first, second, title, filename):
    points = {(phase,row['load'],row['connections'],row['streams'],row['group']):row
              for phase, rows in data['phases'].items() for row in rows if row['label'] == 'HTTP/3'}
    stages = list(data['phase_names'])
    fig, axes = plt.subplots(2, 3, figsize=(12.8, 6.6), sharex=True)
    fig.subplots_adjust(left=.081, right=.978, bottom=.14, top=.76, wspace=.25, hspace=.29)
    fig.text(.055,.925,title,fontsize=20,weight='bold',color='#152C45')
    fig.text(.055,.872,'Two load generators. Gaps show stages with zero valid rounds.',fontsize=10,color='#445A6F')
    labels = [Line2D([],[],color=color,marker='o',label=group) for group,color in COLORS.items()]
    fig.legend(handles=labels,ncol=len(labels),loc='upper left',bbox_to_anchor=(.045,.85),frameon=False,fontsize=9)
    for column, (load, conn, streams, label) in enumerate(SHAPES):
        axes[0,column].set_title(label,loc='left',weight='bold',fontsize=10,color='#152C45')
        for idx, (key, unit) in enumerate((first,second)):
            ax = axes[idx,column]
            style(ax)
            for group,color in COLORS.items():
                rows = [points[stage,load,conn,streams,group] for stage in stages]
                vals = [row.get(key,float('nan')) for row in rows]
                ax.plot(stages,vals,color=color,linewidth=1.9,marker='o',markersize=4)
                partial = [i for i,row in enumerate(rows) if 0 < row['valid'] < row['rounds']]
                ax.plot(partial,[vals[i] for i in partial],color=color,marker='o',markerfacecolor='white',linestyle='none',markersize=5)
            if key == 'rps':
                ax.yaxis.set_major_formatter(FuncFormatter(lambda n,_: f'{n/1000:g}k'))
            if column == 0:
                ax.set_ylabel(unit,color='#243E58')
            ax.set_ylim(bottom=0)
    fig.text(.055,.065,'A Original   B Larger UDP buffer   C QUIC load balancing   D Patch off   E Patch on',fontsize=10,color='#243E58')
    fig.text(.055,.030,'An open marker denotes a median based on fewer than all scheduled rounds.',fontsize=8.5,color='#445A6F')
    fig.savefig(ROOT/filename,dpi=150,facecolor='white')
    plt.close(fig)


def draw_native(rows):
    variants = (('JVM','NIO'), ('JVM','epoll'), ('Native Image','NIO'), ('Native Image','epoll'))
    handlers = ('REST worker pool','REST Uni')
    points = {(row['group'],row['load'],row['connections'],row['streams']):row for row in rows}
    fig, axes = plt.subplots(2,3,figsize=(12.8,6.3))
    fig.subplots_adjust(left=.081,right=.978,bottom=.14,top=.76,wspace=.25,hspace=.39)
    fig.text(.055,.925,'Quarkus REST on JVM and Native Image',fontsize=20,weight='bold',color='#152C45')
    fig.text(.055,.872,'Stock Netty, QUIC load balancing, 8 MiB UDP receive buffers',fontsize=10,color='#445A6F')
    for column,(load,conn,streams,label) in enumerate(SHAPES):
        axes[0,column].set_title(label,loc='left',weight='bold',fontsize=10,color='#152C45')
        for index,(key,unit) in enumerate((('rps','Requests/s'),('p99','P99 (ms)'))):
            ax=axes[index,column]
            style(ax)
            for mid,handler in enumerate(handlers):
                dx=.30*(mid-.5)
                values=[points[f'{runtime} / {transport} / {handler}',load,conn,streams] for runtime,transport in variants]
                ax.bar([n+dx for n in range(len(variants))],[row.get(key,float('nan')) for row in values],.27,color=COLORS[handler],label=handler)
            ax.set_xticks(range(len(variants)),['JVM\nNIO','JVM\nepoll','Native\nNIO','Native\nepoll'])
            if key == 'rps':
                ax.yaxis.set_major_formatter(FuncFormatter(lambda n,_: f'{n/1000:g}k'))
            if column == 0:
                ax.set_ylabel(unit,color='#243E58')
    fig.legend(*axes[0,0].get_legend_handles_labels(),ncol=2,loc='upper left',bbox_to_anchor=(.045,.85),frameon=False,fontsize=9)
    fig.text(.055,.04,'Missing bars indicate zero valid rounds for that handler and runtime.',fontsize=8.5,color='#445A6F')
    fig.savefig(ROOT/'aligned-native-performance.png',dpi=150,facecolor='white')
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('data', nargs='?', type=Path, default=ROOT/'aligned-data.json')
    args = parser.parse_args()
    data = json.loads(args.data.read_text(encoding='utf-8'))
    draw(data, ('rps','Requests/s'), ('p99','P99 (ms)'), 'HTTP/3 throughput and tail latency across the five stages', 'aligned-http3-performance.png')
    draw(data, ('cpu_us','Server CPU µs/request'), ('rss_mib','Server RSS (MiB)'), 'Server processing cost across the five stages', 'aligned-http3-resources.png')
    if 'native' in data:
        draw_native(data['native'])
