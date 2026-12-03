import json
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
from matplotlib import pyplot as plt


ROOT = Path(__file__).resolve().parent
DATA = json.loads((ROOT / 'data.json').read_text(encoding='utf-8'))
INK = '#183150'
GO = '#48596D'
JVM = '#197B73'
NATIVE = '#4B5FAB'
LIGHT = '#F3F6FA'


def label_rps(value):
    return f'{value / 1000:.1f}k'


def save(fig, name, title, subtitle):
    fig.text(.06, .94, title, fontsize=20, weight='bold', color=INK)
    fig.text(.06, .875, subtitle, fontsize=10, color=GO)
    fig.savefig(ROOT / name, dpi=155, facecolor='white')
    plt.close(fig)


def style(ax, axis='x'):
    ax.set_facecolor(LIGHT)
    ax.grid(axis=axis, color='#D8E1EC', linewidth=.7)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, colors=INK)
    for spine in ax.spines.values():
        spine.set_visible(False)


def protocols():
    data = DATA['early']
    fig, ax = plt.subplots(figsize=(9.4, 4.4))
    fig.subplots_adjust(left=.10, right=.96, bottom=.13, top=.70)
    style(ax, 'y')
    for index, (label, values) in enumerate(data['series'].items()):
        positions = [x + .25 * (index - 1) for x in range(3)]
        bars = ax.bar(positions, values, label=label, width=.23, color=(GO, JVM, NATIVE)[index])
        ax.bar_label(bars, labels=[label_rps(value) for value in values], padding=3, color=INK, fontsize=8)
    ax.set_xticks(range(3), data['protocols'])
    ax.set_ylim(0, 111000)
    ax.yaxis.set_major_formatter(lambda value, _: f'{value / 1000:g}k')
    ax.set_ylabel('Requests/s', color=INK)
    ax.legend(ncol=3, loc='lower center', bbox_to_anchor=(.5, 1.01), frameon=False, fontsize=9)
    save(fig, 'protocols.png', 'The early throughput gap was in HTTP/3', data['cohort'])


def metric(ax, title, cases, series, label):
    style(ax)
    ax.set_title(title, loc='left', color=INK, weight='bold', fontsize=11)
    ax.set_xlim(0, max(max(values) for _, values, _ in series) * 1.24)
    count = len(series)
    for index, (name, values, colors) in enumerate(series):
        positions = [i + .31 * (index - (count - 1) / 2) for i in range(len(cases))]
        bars = ax.barh(positions, values, height=.27 if count == 2 else .58, label=name, color=colors)
        ax.bar_label(bars, labels=[label(value) for value in values], padding=5, color=INK, fontsize=9)
    ax.set_yticks(range(len(cases)), cases)
    ax.tick_params(axis='y', pad=7)
    ax.set_ylim(len(cases) - .5, -.5)


def batching():
    data = DATA['batching']
    fig, axes = plt.subplots(ncols=2, figsize=(10.6, 4.3), sharey=True)
    fig.subplots_adjust(left=.23, right=.96, bottom=.12, top=.69, wspace=.17)
    for ax, field, title, label in zip(axes, ('rps', 'cpu'), ('Requests/s', 'Server CPU µs/request'),
                                        (label_rps, lambda value: f'{value:.1f}')):
        series = [('Batching off', data[f'{field}_off'], GO), ('Batching on', data[f'{field}_on'], JVM)]
        metric(ax, title, data['cases'], series, label)
    axes[0].xaxis.set_major_formatter(lambda value, _: f'{value / 1000:g}k')
    fig.legend(*axes[0].get_legend_handles_labels(), loc='center left', bbox_to_anchor=(.05, .79), ncol=2, frameon=False)
    save(fig, 'netty-batching.png', 'One pending send task per QUIC connection', data['cohort'])


def native():
    data = DATA['native']
    fig, axes = plt.subplots(ncols=3, figsize=(12.6, 4.6), sharey=True)
    fig.subplots_adjust(left=.17, right=.96, bottom=.13, top=.76, wspace=.22)
    colors = [GO, JVM, JVM, NATIVE, NATIVE]
    for ax, field, title, label in zip(axes, ('rps', 'cpu', 'rss_mib'),
                                       ('Requests/s', 'Server CPU µs/request', 'Peak RSS (MiB)'),
                                       (label_rps, lambda value: f'{value:.1f}', lambda value: f'{value:.0f}')):
        metric(ax, title, data['cases'], [('', data[field], colors)], label)
    axes[0].xaxis.set_major_formatter(lambda value, _: f'{value / 1000:g}k')
    save(fig, 'native-and-epoll.png', 'REST Uni across builds and transports', data['cohort'])


if __name__ == '__main__':
    protocols()
    batching()
    native()
