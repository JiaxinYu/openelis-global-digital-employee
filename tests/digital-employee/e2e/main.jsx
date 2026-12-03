import React, { useState } from "react";
import ReactDOM from "react-dom";
import { BrowserRouter as Router, Switch, Route, Link } from "react-router-dom";
import { Button, Modal } from "@carbon/react";
import "@carbon/styles/css/styles.css";

import UserSessionDetailsContext from "../../../frontend/src/UserSessionDetailsContext";
import {
  DigitalEmployeeProvider,
  DigitalEmployeeWidget,
} from "../../../frontend/src/components/digitalEmployee";

function HomePage() {
  return (
    <main style={{ padding: 24 }}>
      <h1 data-testid="oe-page-heading">OpenELIS Global Dashboard</h1>
      <p>Core clinical laboratory dashboard.</p>
    </main>
  );
}

function SampleEntryPage() {
  const [labNo, setLabNo] = useState("");
  const [referringSite, setReferringSite] = useState("Central Clinic");
  const [priority, setPriority] = useState("ROUTINE");
  const [urgentFlag, setUrgentFlag] = useState(false);
  const [notes, setNotes] = useState("");
  const [submitCount, setSubmitCount] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);

  const isValid = labNo.trim().length >= 3;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitCount((c) => c + 1);
    try {
      await fetch("/api/openelis/sample-submit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ labNo, referringSite, priority, urgentFlag, notes }),
      });
    } catch {
      // Ignore in offline test
    }
  };

  return (
    <main style={{ padding: 24, maxWidth: 680 }}>
      <h1 data-testid="oe-page-heading">Sample / Order Entry</h1>
      <form id="oe-sample-form" onSubmit={handleSubmit}>
        <div style={{ marginBottom: 12 }}>
          <label htmlFor="labNo">Accession Number</label>
          <input
            id="labNo"
            name="labNo"
            type="text"
            value={labNo}
            onChange={(e) => setLabNo(e.target.value)}
            style={{ display: "block", width: "100%", padding: 8 }}
          />
        </div>

        <div style={{ marginBottom: 12 }}>
          <label htmlFor="referringSite">Referring Site</label>
          <input
            id="referringSite"
            name="referringSite"
            type="text"
            value={referringSite}
            onChange={(e) => setReferringSite(e.target.value)}
            style={{ display: "block", width: "100%", padding: 8 }}
          />
        </div>

        <div style={{ marginBottom: 12 }}>
          <label htmlFor="priority">Sample Priority</label>
          <select
            id="priority"
            name="priority"
            value={priority}
            onChange={(e) => setPriority(e.target.value)}
            style={{ display: "block", width: "100%", padding: 8 }}
          >
            <option value="ROUTINE">ROUTINE</option>
            <option value="STAT">STAT</option>
          </select>
        </div>

        <div style={{ marginBottom: 12 }}>
          <label htmlFor="urgentFlag">
            <input
              id="urgentFlag"
              name="urgentFlag"
              type="checkbox"
              checked={urgentFlag}
              onChange={(e) => setUrgentFlag(e.target.checked)}
            />{" "}
            Urgent Clinical Flag
          </label>
        </div>

        <div style={{ marginBottom: 12 }}>
          <label htmlFor="clinicalNotes">Clinical Notes</label>
          <textarea
            id="clinicalNotes"
            name="clinicalNotes"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            style={{ display: "block", width: "100%", padding: 8 }}
          />
        </div>

        {/* Security Blacklist Fields (TC-FORM-001 & TC-FORM-007) */}
        <div style={{ marginBottom: 12 }}>
          <label htmlFor="operatorPassword">Operator Password</label>
          <input
            id="operatorPassword"
            name="password"
            type="password"
            defaultValue="do-not-touch-pwd"
            style={{ display: "block", width: "100%", padding: 8 }}
          />
        </div>
        <input id="_csrf" name="_csrf" type="hidden" defaultValue="csrf-token-original" />
        <div style={{ marginBottom: 12 }}>
          <label htmlFor="lockedSystemId">Locked System ID</label>
          <input
            id="lockedSystemId"
            name="lockedSystemId"
            type="text"
            disabled
            defaultValue="SYS-LOCKED-001"
            style={{ display: "block", width: "100%", padding: 8 }}
          />
        </div>

        <div data-testid="oe-react-state" style={{ marginBottom: 12, fontFamily: "monospace" }}>
          {JSON.stringify({ labNo, referringSite, priority, urgentFlag, notes, isValid, submitCount })}
        </div>

        <div style={{ display: "flex", gap: 12 }}>
          <Button type="submit" kind="primary" data-testid="oe-form-submit-btn">
            Save Sample
          </Button>
          <Button type="button" kind="secondary" data-testid="oe-open-modal-btn" onClick={() => setModalOpen(true)}>
            Open Confirm Modal
          </Button>
        </div>
      </form>

      <Modal
        open={modalOpen}
        modalHeading="OpenELIS Confirmation Modal"
        primaryButtonText="Confirm"
        secondaryButtonText="Cancel"
        onRequestClose={() => setModalOpen(false)}
        onRequestSubmit={() => setModalOpen(false)}
      >
        <p data-testid="oe-modal-body">Carbon Modal must remain unobstructed by Digital Employee Widget.</p>
      </Modal>
    </main>
  );
}

function ResultValidationPage() {
  return (
    <main style={{ padding: 24 }}>
      <h1 data-testid="oe-page-heading">Result Validation</h1>
      <p>Pending validation worklist page.</p>
    </main>
  );
}

function LegacyJspPage() {
  return (
    <main style={{ padding: 24 }} data-legacy-jsp="true">
      <h1 data-testid="oe-page-heading">Legacy JSP Entry</h1>
      <p>Legacy JSP view.</p>
    </main>
  );
}

function App() {
  const [userSessionDetails] = useState({
    authenticated: true,
    loginName: "qa_admin",
    roles: ["Global Administrator"],
  });

  return (
    <UserSessionDetailsContext.Provider value={{ userSessionDetails }}>
      <Router>
        <nav style={{ display: "flex", gap: 16, padding: "12px 24px", background: "#161616", color: "#fff" }}>
          <Link to="/" style={{ color: "#fff" }} data-testid="nav-home">Home</Link>
          <Link to="/SamplePatientEntry" style={{ color: "#fff" }} data-testid="nav-sample">Sample Entry</Link>
          <Link to="/ResultValidation" style={{ color: "#fff" }} data-testid="nav-validation">Result Validation</Link>
          <Link to="/LegacyEntry.do" style={{ color: "#fff" }} data-testid="nav-legacy">Legacy JSP</Link>
        </nav>
        <DigitalEmployeeProvider>
          <Switch>
            <Route path="/" exact component={HomePage} />
            <Route path="/SamplePatientEntry" component={SampleEntryPage} />
            <Route path="/ResultValidation" component={ResultValidationPage} />
            <Route path="/LegacyEntry.do" component={LegacyJspPage} />
            <Route path="*" component={HomePage} />
          </Switch>
          <DigitalEmployeeWidget />
        </DigitalEmployeeProvider>
      </Router>
    </UserSessionDetailsContext.Provider>
  );
}

ReactDOM.render(<App />, document.getElementById("root"));
