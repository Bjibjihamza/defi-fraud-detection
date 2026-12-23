import { Fragment } from 'react';
import { ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { Resource } from '../../api/client';
import { CopyHash, DataSection, Panel } from '../../components/Monitor';
import { exactTime, formatCount, operationLabels } from '../../lib/format';
import { Row } from '../investigation/parts';
import { STATIC, mlApi } from './api';
import type { Datasets, ModelReport } from './api';
import { CANDIDATES, CANDIDATE_KEYS, HOME, OPERATIONS, percent, ratio } from './model';
import { Provenance, Table, useHash, useReport } from './parts';

const provenanceNames: Record<string, string> = {
  normal_training: 'Normal training events', supervised_training: 'Supervised training events', supervised_labels: 'Supervised training labels',
  validation: 'Validation events', validation_labels: 'Validation labels',
};

function Method({ datasets }: { datasets: Datasets }) {
  const size = (key: string) => {
    const item = datasets.datasets.find((dataset) => dataset.key === key);
    return item ? `${formatCount(item.events)} events, ${item.campaigns} campaigns` : 'Not available';
  };
  const steps: [string, string][] = [
    ['Synthetic campaigns', 'Simulated wallets with known scenarios and separate seeds'],
    ['Point-in-time features', '11 inputs from earlier events only'],
    ['Training', size('supervised')],
    ['Validation', `${size('validation')}. Used to select the model`],
    ['Calibration', 'Scores ranked against validation normals of the same operation'],
    ['Frozen model', 'Files and thresholds fixed by checksum'],
    ['Independent test', `${size('test')}. Not used for any choice`],
    ['Live inference', 'Unlabelled events from the local chain'],
  ];
  return <ol className="ml-flow" aria-label="Methodology steps">{steps.map(([title, text], index) => (
    <li key={title}><b>{index + 1}</b><strong>{title}</strong><span>{text}</span></li>
  ))}</ol>;
}

function Facts({ data }: { data: ModelReport }) {
  const { model } = data;
  return (
    <div className="ml-columns">
      <Panel id="ml-model" title="Deployed model" subtitle="Frozen. It is not retrained or changed by this workspace.">
        <div className="inv-body"><dl>
          <Row label="Version"><code>{model.version}</code></Row>
          <Row label="Type">Random Forest, a supervised classifier</Row>
          <Row label="Inputs">{model.features.length} features, {model.model_columns} columns after preprocessing. <Link className="net-link" to={`${HOME}/data-quality#ml-features`}>Definitions</Link></Row>
          <Row label="Thresholds">Elevated ≥ {model.thresholds.elevated} · Critical ≥ {model.thresholds.critical}</Row>
          <Row label="Seed">{model.seed}</Row>
          <Row label="Frozen file">{exactTime(model.frozen_at)}</Row>
          <Row label="SHA-256"><CopyHash value={model.sha256} label="model checksum" /></Row>
          <Row label="Libraries">{Object.entries(model.libraries).map(([name, version]) => `${name} ${version}`).join(' · ')}</Row>
        </dl></div>
      </Panel>
      <Panel id="ml-parameters" title="Training and preprocessing" subtitle="Values stored with the frozen model">
        <div className="inv-body">
          <dl>
            <Row label="Hyperparameters"><ul className="ml-tags">{Object.entries(model.parameters).map(([name, value]) => <li key={name}><code>{name} = {String(value)}</code></li>)}</ul></Row>
            <Row label="Numeric inputs">Logarithm, training median for missing values, missing indicators for the averages, robust scaling</Row>
            <Row label="Yes or no inputs">Passed unchanged</Row>
            <Row label="Operation">One-hot encoded</Row>
          </dl>
          <details><summary>Training data checksums</summary><dl>{Object.entries(model.training_provenance).map(([key, value]) => (
            <Row key={key} label={provenanceNames[key] ?? key}><CopyHash value={value} label={`${key} checksum`} /></Row>
          ))}</dl></details>
        </div>
      </Panel>
    </div>
  );
}

function Selection({ data }: { data: ModelReport }) {
  const { model } = data;
  return (
    <Panel id="ml-selection" title="Why this model was selected" subtitle="Validation results at the elevated threshold. The test split was not used.">
      <Table label="Validation comparison" head={['Candidate', 'Learning', 'Fitted on', 'Recall', 'False positive rate', 'Average precision']}>
        {CANDIDATE_KEYS.map((key) => {
          const { name, learning, training } = CANDIDATES[key];
          const metric = model.validation[key].elevated;
          return (
            <tr key={key} className={key === model.kind ? 'is-selected' : undefined}>
              <td><strong>{name}</strong>{key === model.kind && <span className="table-meta">Selected</span>}</td><td>{learning}</td><td>{training}</td>
              <td>{percent(metric.recall)}</td><td>{percent(metric.false_positive_rate)}</td><td>{ratio(metric.pr_auc_average_precision)}</td>
            </tr>
          );
        })}
      </Table>
      <div className="inv-body ml-after">
        <p className="inv-text">Rule fixed before testing: highest recall at the elevated threshold among the learned models, then critical recall, then average precision. The learned models share one validation false positive rate because their scores are calibrated on the same validation normals. The baseline has many equal scores, so its rate is lower.</p>
        <p className="inv-text"><strong>A supervised Random Forest</strong> learns the difference between labelled normal and anomalous events, so it recognises the anomaly types it was shown. <strong>An unsupervised Isolation Forest</strong> sees only normal events and isolates unusual ones, without learning what an anomaly looks like.</p>
      </div>
    </Panel>
  );
}

function Calibration({ data }: { data: ModelReport }) {
  const { calibration } = data.model;
  return (
    <Panel id="ml-calibration" title="How to read the score" subtitle="An experimental anomaly ranking, not a probability of fraud">
      <div className="inv-body">
        <p className="inv-text">The score is the percentage of normal validation events of the same operation with a strictly lower raw output. A score of 99 means that the raw output was higher than for 99% of those normal events. It says nothing about how many such events are anomalous.</p>
      </div>
      <Table label="Calibration by operation" head={['Operation', 'Normal validation events', 'Raw output above, for elevated', 'Raw output above, for critical']}>
        {OPERATIONS.map((operation) => (
          <tr key={operation} data-operation={operation}><td>{operationLabels[operation]}</td><td>{formatCount(calibration[operation].validation_normals)}</td>
            <td>{calibration[operation].elevated.toFixed(4)}</td><td>{calibration[operation].critical.toFixed(4)}</td></tr>
        ))}
      </Table>
      <div className="inv-body ml-after">
        <p className="inv-caution">A repayment becomes critical at a raw output of only {calibration.LOAN_REPAID.critical.toFixed(3)}, against {calibration.PAYMENT.critical.toFixed(3)} for a payment. Training data has no anomalous repayments, so the forest gives normal repayments very low outputs and a small change is enough to reach the top of the ranking. <Link to={`${HOME}/shift#ml-repayments`}>See the effect on live repayments</Link></p>
        <p className="net-note">With {calibration.LOAN_ISSUED.validation_normals} normal loan originations, one validation event moves that score by {(100 / calibration.LOAN_ISSUED.validation_normals).toFixed(2)} points.</p>
      </div>
    </Panel>
  );
}

export function Overview() {
  const model: Resource<ModelReport> = useReport(mlApi.model, STATIC);
  const datasets = useReport(mlApi.datasets, STATIC);
  useHash(Boolean((model.data || model.error) && (datasets.data || datasets.error)));
  return (
    <>
      <Panel id="ml-method" title="From simulation to live scoring" subtitle="Every labelled event is synthetic. Live events have no labels.">
        <DataSection resource={datasets} label="methodology">{(data) => <div className="inv-body"><Method datasets={data} />
          <p className="ml-links"><Link className="button" to={`${HOME}/evaluation`}>Test results <ArrowRight size={14} aria-hidden="true" /></Link>
            <Link className="button" to={`${HOME}/shift`}>Live differences <ArrowRight size={14} aria-hidden="true" /></Link></p></div>}</DataSection>
      </Panel>
      <DataSection resource={model} label="model documentation">{(data) => (
        <Fragment><Facts data={data} /><Calibration data={data} /><Selection data={data} /><Provenance report={data} /></Fragment>
      )}</DataSection>
    </>
  );
}
