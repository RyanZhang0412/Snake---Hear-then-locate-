Data supporting the report
==========================

The six CSV files below contain the results for the conditions discussed
in the final report's single-speaker and two-talker localization tests.
The three-environment CSVs provide the direction and window data behind
Section 5.2 / Table 2 (quiet study room, expo floor, and loud fan).
The two-speaker CSVs provide the trial and window data behind Section 5.3 /
Table 3 (speaker separation, relative level, and wall reflection).
The SNR-sweep CSVs give additional noise/SNR results related to Section 5.2;
their full sweep is not tabulated in the report.

two_speaker_eval/
  Evaluation of two people speaking at the same time (report Section 5.3).
  sweep.py       144 offline tests through the real C++ two-speaker stage
                 (src/algorithms/native/xvf_core --multitest): angle
                 between speakers 15-180 deg, second speaker 0/-6/-12 dB,
                 wall reflection 0.4/0.8. Needs the two test clips 0.wav and
                 1.wav from the sherpa-onnx KWS model package in
                 two_speaker_eval/wavs/.
  sweep.json     raw results, one row per trial (fraction of overlap time
                 with both / one / no speaker detected, beam within 20 deg)
  rescore.py     reruns the trials and scores them at 20 and 7.5 deg
                 -> sweep_thresholds.json (the report uses 7.5 deg)
  detail.py      per-speaker detection and beam angle error per window
                 -> sweep_detail.json
  diag.py        classifies why a speaker was missed (wall reflection vs. no
                 second beam)
  plot_sweep.py  makes fig_two_speaker_detection.png (7.5 deg threshold)
  The CSV files below correspond to the Section 5.3 / Table 3 conditions.
  two_speaker_trials.csv   trial-level results for the 144 runs
  two_speaker_windows.csv  9,264 overlapping-window results

single_speaker_noise/
  One talker in noise, 32 directions (azimuth 0-315 deg in 45 deg steps x
  elevation -20/0/20/40 deg), localizer of src/algorithms/localization.
  sim_noise.py      SNR sweep (30 to -5 dB) for sensor, diffuse and one
                    directional noise source -> results.json,
                    fig_single_speaker_noise.png
  environments.py   named environments (quiet room, office, classroom, cafe,
                    expo floor, next to a fan), background level in dBA with
                    the talker assumed at 65 dBA at 1 m -> environments.json,
                    fig_environments.png (15 deg threshold);
                    "python environments.py quiet expo fan_close" ->
                    environments_quiet_expo_fan_close.json with every
                    window error (the report uses < 7.5 deg)
  Needs the clips in two_speaker_eval/wavs/. The three-environment CSVs
  correspond to Section 5.2 / Table 2; the SNR CSVs extend its noise test.
  single_speaker_3env_utterances.csv    32 directions in each of 3 environments
  single_speaker_3env_windows.csv       detected-window results; Table 2 also
                                        reports windows with no direction
  single_speaker_snr_per_direction.csv  direction-level SNR sweep results
  single_speaker_snr_summary.csv        aggregate SNR sweep results

report_figures/
  Figures used in the report and poster.
  Field tests and captures: fig_latency, fig_calibration, fig_finger_calibration,
              fig_lidar_dynamic_removal, fig_map_preview, fig_game,
              fig_bond_sphere_panel (game screenshot with generated talker input)
  Offline tests (generated audio): fig_gcc_phat, fig_srp_map, fig_srp_detections,
              fig_tf_votes_two_talkers, fig_elevation_accuracy
