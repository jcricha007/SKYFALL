"""Versioned REDPOINT host contract; no SKYFALL format mutation or executable launch."""
import argparse
import json
import hashlib
from pathlib import Path
from . import aircraft_project as project


def describe(document):
    document=project.validate(document)
    return dict(protocol=1,kind='redpoint-project-contract',project_id=document['id'],
        project_revision=document['revision'],design=document['design'],
        active_scenario=document.get('active_scenario','Default'),scenarios=project.scenario_names(document),
        inputs_sha256=project.binding(document),assets=document['assets'],readiness=project.readiness(document),
        producer_configuration_id=project.configuration_id(document) if document['design']['sha256'] else None,
        supported_operations=['inspect','load','save','save-as','select-scenario','update-scenario','rebind-design','compile'],
        physical_qualification='not_assessed')


class ProjectAdapter:
    """Host holds this adapter; source digests provide optimistic stale-save refusal."""
    def __init__(self):self.document=None;self.path=None;self.sha256=None

    def load(self,path):
        path=Path(path);raw=project.read_raw(path)
        document=project.load_captured(raw, path.parent)
        if project.read_raw(path)!=raw:raise ValueError('Project changed while loading')
        self.document=document;self.path=path;self.sha256=hashlib.sha256(raw).hexdigest()
        return describe(document)

    def save(self,document,path=None):
        document=project.validate(document);target=self.path if path is None else Path(path)
        if target is None:raise ValueError('A destination is required')
        expected=self.sha256 if self.path is not None and target.resolve()==self.path.resolve() else None
        pin=(project.save_portable(target,document,self.path.parent,expected_sha256=expected)
             if self.path is not None else project.save(target,document,expected_sha256=expected))
        self.document=document;self.path=target;self.sha256=pin
        return describe(document)

    def select(self,name):
        if self.document is None:raise ValueError('Load a project first')
        self.document=project.select_scenario(self.document,name)
        return describe(self.document)

    def update(self,scenario):
        """Apply host edits through the same invalidation rules as the desktop."""
        if self.document is None:raise ValueError('Load a project first')
        candidate=project.revise(self.document,scenario=scenario)
        description=describe(candidate)
        self.document=candidate
        return description

    def rebind(self,design):
        if self.document is None:raise ValueError('Load a project first')
        candidate=project.revise(self.document,design=design)
        description=describe(candidate)
        self.document=candidate
        return description

    def compile(self):
        if self.document is None:raise ValueError('Load a project first')
        if self.path is None:raise ValueError('Save the project before compiling attached assets')
        project.verify_assets(self.document,self.path.parent)
        candidate=project.compile_project(self.document)
        description=describe(candidate)
        self.document=candidate
        return description


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('project',type=Path)
    args=parser.parse_args(argv);adapter=ProjectAdapter();print(json.dumps(adapter.load(args.project),indent=2))


if __name__=='__main__':main()
