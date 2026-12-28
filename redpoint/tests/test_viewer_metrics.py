import pytest
from redpoint.viewer_metrics import summarize,instrument


def test_frames_resolve_quantiles_and_stale_pose_failures(tmp_path):
    path=tmp_path/'frames.csv'
    header='frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n'
    rows=''.join(f'{i},0.016,0.03,0.05,{i/60},2,1920,1080\n' for i in range(120))
    path.write_text(header+rows)
    report=summarize(path)
    assert report['status']=='passed' and report['frame_ms']['p99']==16
    assert report['resolutions']==[(1920,1080)]
    path.write_text(header+rows.replace(',0.03,',',0.4,'))
    assert summarize(path)['status']=='failed'
    path.write_text(header+rows.replace('0.016','nan'))
    with pytest.raises(ValueError):summarize(path)


def test_invalid_input_leaves_output_available_for_retry(tmp_path, capsys):
    from redpoint.viewer_metrics import main

    frames = tmp_path / 'frames.csv'
    output = tmp_path / 'report.json'
    frames.write_text('invalid header\n')
    with pytest.raises(SystemExit) as failure:
        main([str(frames), '--output', str(output)])
    assert failure.value.code == 2
    assert 'Unsupported viewer metrics header' in capsys.readouterr().err
    assert not output.exists()
    frames.write_text('frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n' +
        ''.join(f'{i},0.016,0.03,0.05,{i/60},2,1920,1080\n' for i in range(120)))
    main([str(frames), '--output', str(output)])
    import json
    assert json.loads(output.read_text(encoding='utf-8'))['status'] == 'passed'


def test_new_output_replaces_only_ephemeral_metrics_selector(tmp_path):
    command=instrument(['viewer','project','-OxcartStl=plane.stl','-RedpointMetrics=old.csv'],tmp_path)
    assert '-OxcartStl=plane.stl' in command
    assert len([x for x in command if x.startswith('-RedpointMetrics=')])==1
    assert 'old.csv' not in ' '.join(command)


@pytest.mark.parametrize('width,clock,lag',[(0,True,.05),(1920,False,.05),(1920,True,-1)])
def test_no_visible_viewport_or_advancing_render_cannot_pass(tmp_path,width,clock,lag):
    path=tmp_path/'frames.csv'
    path.write_text('frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n'+
        ''.join(f'{i},0.016,0.03,{lag},{i/60 if clock else 0},2,{width},1080\n' for i in range(120)))
    assert summarize(path)['status']=='inconclusive'
