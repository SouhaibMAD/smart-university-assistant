# clip_zscore (Houda) - BraTS 2021
1. Technique : par patient et par modalité, sur le cerveau (voxels != 0), on coupe les valeurs extrêmes puis on applique un z-score ; le fond reste à 0.
2. Paramètres : clip aux percentiles 0,5 % et 99,5 %, z-score = (v - moyenne) / écart-type, seed = 42, float32, mêmes shape/orientation, labels (0,1,2,4) inchangés.
3. Données : split.json commun (200 train / 40 val / 60 test), sortie `case_id_modalite.npy` (300 x 4 = 1200 fichiers) + `case_id_seg.npy`.
4. Temps : voir `preprocess_log.csv` (temps moyen par patient, 4 modalités) - à compléter : ___ s.
5. Modèle B : 2D U-Net MONAI, 30 epochs, AdamW lr 1e-3, DiceCE ; résultats Dice WT/TC/ET et HD95 dans `test_results_summary_modelB.csv`.
