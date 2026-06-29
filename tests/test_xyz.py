import unittest

from process_arpae_retriever import run_arpae_retriever as main_function


class Test(unittest.TestCase):
    """
    Test class for the ARPAE retriever module.
    """

    def test_xyz(self):
        """
        test_xyz checks that the main function runs and returns a dict with a status.
        """
        res = main_function(
            variable_codes=["B13011"],
            time_range=["2025-03-18T09:00:00", "2025-03-18T14:00:00"],
            out_format="geojson",
            debug=False,
            verbose=False
        )
        self.assertIsInstance(res, dict, "The main function should return a dictionary.")
        self.assertIn('status', res, "The result should contain a 'status' key.")


if __name__ == '__main__':
    unittest.main()
