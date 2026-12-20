"use client";
import React, { useState } from 'react';
import { Glyph, type GlyphName } from '../ui/Icons';
import { AblationTab } from './AblationTab';
import { ClassifierBenchmarkTab } from './ClassifierBenchmarkTab';
import { ConformanceEngineTab } from './ConformanceEngineTab';
import { JuryEvaluationTab } from './JuryEvaluationTab';
import { ArchonGuardTab } from './ArchonGuardTab';

export function EvaluationDashboard() {
  const [activeTab, setActiveTab] = useState<number>(7);

  const tabs = [
    { id: 7, label: 'SCIP ablation', sub: 'Code Intelligence Δ', icon: 'zap' as GlyphName },
    { id: 8, label: 'Layer classifier', sub: 'Kev vs Groq vs Laya', icon: 'network' as GlyphName },
    { id: 9, label: 'Conformance engine', sub: 'AST → graph → Tarjan → rules', icon: 'search' as GlyphName },
    { id: 10, label: 'Bias jury', sub: '5 local jurors · majority vote', icon: 'scale' as GlyphName },
    { id: 11, label: 'Archon Guard', sub: 'ADK + CrewAI · A2A · MCP · 5-layer safety', icon: 'shield' as GlyphName },
  ];

  return (
    <div className="min-h-full bg-canvas text-fg-soft font-sans antialiased pb-16">
      {/* Top Banner with Navigation & Controls */}
      <div className="border-b border-line-subtle bg-surface/95 backdrop-blur-md sticky top-[56px] z-40">
        <div className="max-w-[1440px] mx-auto px-4 md:px-8 py-3 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 rounded-panel bg-accent/15 border border-accent/30 flex items-center justify-center text-accent-fg font-bold text-sm">
              <Glyph name="chart" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-bold text-fg-strong font-mono tracking-tight">
                  Evaluation &amp; Benchmark Dashboard
                </span>
                <span className="text-xs font-mono px-2 py-0.2 rounded-full bg-success/15 text-success border border-success/30 font-semibold">
                  OFFLINE SNAPSHOT
                </span>
              </div>
              <p className="text-xs font-mono text-fg-subtle">
                SCIP Ablation, Layer Classifier, Conformance Engine, Bias Jury &amp; Archon Guard
              </p>
            </div>
          </div>
        </div>

        {/* Stepper Navigation Tabs */}
        <div className="max-w-[1440px] mx-auto px-4 md:px-8">
          <div className="flex flex-wrap items-center gap-1 py-2">
            {tabs.map((tab) => {
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  onClick={() => setActiveTab(tab.id)}
                  title={tab.sub}
                  aria-current={isActive ? 'page' : undefined}
                  className={`px-2.5 py-1 rounded-control text-xs font-mono transition-all cursor-pointer whitespace-nowrap flex items-center gap-1.5 ${
                    isActive
                      ? 'bg-selected text-accent-fg border border-accent/40 font-bold '
                      : 'bg-raised text-fg-muted hover:text-fg-soft hover:bg-overlay border border-line'
                  }`}
                >
                  <span className="text-sm"><Glyph name={tab.icon} /></span>
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Main Tab Content Viewport */}
      <main className="max-w-[1440px] mx-auto px-4 md:px-8 pt-8">
        {activeTab === 7 && <AblationTab />}
        {activeTab === 8 && <ClassifierBenchmarkTab />}
        {activeTab === 9 && <ConformanceEngineTab />}
        {activeTab === 10 && <JuryEvaluationTab />}
        {activeTab === 11 && <ArchonGuardTab onNavigateTab={setActiveTab} />}
      </main>
    </div>
  );
}
